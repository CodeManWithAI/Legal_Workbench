"""AR01：保留日常矩阵和原件，用途与旧派发隔离。"""

from contextlib import contextmanager
from hashlib import sha256

import pytest
from caseaxis import ai, ai_dispatch, argument_scope
from caseaxis.protocol import Problem
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from database.migrate import migrate
from scripts.diagnose import check_postgres
from tests.conftest import isolated_space
from tests.test_ai_continuity import downgrade, summary, tables
from tests.test_ai_storage import create
from tests.test_case_commands import info
from tests.test_case_team import post
from tests.test_intake_originals import row
from tests.test_legal_citations import LAW, save
from tests.test_org_facts import prepare_evidence
from tests.test_reasoning import draft

V19 = "v19_argument_review"
V18 = "v18_reasoning"


def test_upgrade_matrix(kit, space, runtime, monkeypatch):
    name, admin = space
    assert name.startswith("caseaxis_test_")
    lead, assistant, case, root, items, _ = kit
    monkeypatch.delenv("CASEAXIS_ARGUMENTS", raising=False)
    migrate(name, V18)
    prepare_evidence(kit)
    law = save(lead, case, LAW)
    path = root + "/reasoning"
    board = info(lead, path)
    payload = draft(
        board,
        support_ids=[board["sources"][0]["id"]],
        citation_ids=[law["id"]],
        gap="尚缺交付凭证",
    )
    target = path + "/" + post(lead, path, payload, None)["id"]
    post(
        lead,
        target + "/decision",
        {
            "version": board["version"],
            "decision": "confirm",
            "reason": "确认缺口",
        },
        1,
    )
    post(
        lead,
        target + "/task",
        {
            "version": board["version"],
            "title": "补交回单",
            "owner_id": info(assistant, case + "/intake-options")["viewer"],
        },
        2,
    )

    def originals():
        result = []
        for item in items:
            record = row(lead, item)
            version = record["file_version_id"]
            response = lead.client.get(item + "/original?file_version_id=" + version)
            assert response.status_code == 200
            assert sha256(response.content).hexdigest() == record["sha256"]
            result.append((version, record["sha256"]))
        return result

    old_rows = info(lead, path)["rows"]
    assert old_rows[0]["state"] == "CONFIRMED" and old_rows[0]["tasks"]
    files = originals()
    old = tables(admin, V18)
    before = summary(admin, old)
    for version in (V19, V19, "v11_parsing"):
        migrate(name, version)
        check_postgres(runtime)
        assert summary(admin, old) == before
        new = tables(admin, V19) - old
        assert {"argument_snapshot", "argument_draft", "hearing_turn"} <= new
        assert "agent_flow" not in new
        assert all(n == 0 for n, _ in summary(admin, new).values())
    assert originals() == files
    assert info(lead, path)["rows"] == old_rows
    assert not info(lead, "/api/v1/case-options").get("case_arguments")
    assert lead.client.get(root + "/arguments/options").status_code == 404
    with runtime.db.connect() as db:
        assert not argument_scope.enabled(db)
        for table in (
            "argument_snapshot",
            "argument_plan",
            "argument_draft",
            "argument_decision",
            "argument_event",
            "hearing_turn",
        ):
            assert not db.scalar(
                text(
                    "SELECT has_any_column_privilege(:t,'UPDATE') OR has_table_privilege(:t,'DELETE')"
                ),
                {"t": table},
            )


def test_lab_and_rollback(monkeypatch):
    monkeypatch.setenv("CASEAXIS_ARGUMENTS", "1")
    with contextmanager(isolated_space)() as (name, admin):
        migrate(name, "v15_agents")
        with pytest.raises(DBAPIError, match="演练库"):
            migrate(name, V19)
        assert "agent_flow" in tables(admin, "v15_agents")
        with admin.connect() as db:
            assert not argument_scope.enabled(db)
            assert not db.scalar(text("SELECT to_regclass('public.argument_plan')"))
    with contextmanager(isolated_space)() as (name, admin):
        migrate(name, V18)
        old = tables(admin, V18)
        with admin.connect() as db:
            assert not argument_scope.enabled(db)
        migrate(name, V19)
        with admin.connect() as db:
            assert argument_scope.enabled(db)
        downgrade(admin, V18)
        assert tables(admin, V18) == old


def test_purpose_and_legacy_dispatch():
    with contextmanager(isolated_space)() as (name, admin):
        migrate(name, V19)
        with admin.begin() as db:
            scope, case, member = create(db)
            args = dict(scope, c=case, m=member)

            def insert(purpose, sample):
                return db.scalar(
                    text("""
                    INSERT INTO ai_run(firm_id,case_id,actor_id,member_id,purpose,sample,
                      input_version,state,total)
                    VALUES(:firm,:c,:mid,:m,:p,:s,1,'QUEUED',1) RETURNING id"""),
                    dict(args, p=purpose, s=sample),
                )

            for purpose in ("SAMPLE", "PARSING", "ARGUMENT", "PRACTICE"):
                with pytest.raises(IntegrityError), db.begin_nested():
                    insert(purpose, None if purpose == "SAMPLE" else "single")
                run = insert(purpose, "single" if purpose == "SAMPLE" else None)
                if purpose in ("SAMPLE", "PARSING"):
                    continue
                unit = db.scalar(
                    text("""
                    INSERT INTO work_unit(run_id,pool,shard,stage,priority,mandatory,state)
                    VALUES(:r,'daily',0,'draft',1,true,'QUEUED') RETURNING id"""),
                    {"r": run},
                )
                event = db.scalar(
                    text("""
                    INSERT INTO ai_outbox(unit_id,generation,state)
                    VALUES(:u,1,'publishing') RETURNING id"""),
                    {"u": unit},
                )
                ai_dispatch.confirmed(db, event)
                assert not ai_dispatch.delivered(db, event, "daily")
                assert (
                    db.scalar(
                        text("SELECT state FROM ai_outbox WHERE id=:id"), {"id": event}
                    )
                    == "publishing"
                )
                assert ai_dispatch.outgoing(db) == []
                db.execute(
                    text("UPDATE ai_outbox SET state='relayed' WHERE id=:id"),
                    {"id": event},
                )
                assert not ai_dispatch.claim(db) and not ai_dispatch.claim(
                    db, parsing=True
                )
                lease = db.scalar(
                    text("""
                    INSERT INTO work_attempt(unit_id,attempt_no,lease_until,state)
                    VALUES(:u,0,now()+interval '1 minute','CLAIMED') RETURNING lease_id"""),
                    {"u": unit},
                )
                assert not ai_dispatch.heartbeat(db, lease, parsing=True)
                assert not ai_dispatch.heartbeat(db, lease)
                assert not ai_dispatch.finish(db, lease)
                with pytest.raises(Problem):
                    ai.stop(db, ai.run_row(db, run), "CANCELLED", "CANCELLED")
                assert ai.run_row(db, run).state == "QUEUED"
