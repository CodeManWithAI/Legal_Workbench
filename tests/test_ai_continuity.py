"""带原件、待扫描项、业务历史的 V0.4 兼容演练。仅隔离库随 verify 运行。"""

from hashlib import sha256
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from caseaxis import worker
from caseaxis.runtime import ROOT, database
from sqlalchemy import text

from database.migrate import migrate
from tests.support import Browser
from tests.test_ai_web_api import sample
from tests.test_case_commands import data, headers, info, new
from tests.test_intake_flow import FILES, manifest, post, prepared, submit
from tests.test_intake_originals import row
from tests.test_org_facts import fact_input, propose
from tests.test_org_library import make_unit, review, search

OLD = "v9_origins"
NEW = "v10_ai"


@pytest.fixture(scope="module", autouse=True)
def before_ai(request, space):
    if not request.config.getoption("--live"):
        pytest.skip("带原件的业务连续性测试随 verify 运行")
    name, engine = space
    assert name.startswith("caseaxis_test_") and name == engine.url.database
    with pytest.MonkeyPatch.context() as env:
        env.delenv("CASEAXIS_AI_FIXTURES", raising=False)
        downgrade(engine, OLD)
        yield


def downgrade(engine, target):
    assert engine.url.database.startswith("caseaxis_test_")
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "database/migrations"))
    with engine.begin() as db:
        assert db.scalar(text("SELECT current_database()")) == engine.url.database
        cfg.attributes["connection"] = db
        command.downgrade(cfg, target)


def tables(engine, expected):
    with engine.connect() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == expected
        return set(
            db.scalars(
                text("""SELECT tablename FROM pg_tables WHERE schemaname='public'
            AND tablename<>'alembic_version'""")
            )
        )


def summary(engine, names):
    """只从隔离库读取行数和整表摘要，不导出业务数据。"""
    assert engine.url.database.startswith("caseaxis_test_")
    with engine.connect() as db:
        return {
            table: tuple(
                db.execute(
                    text(f"""
            SELECT count(*),md5(string_agg(doc,',' ORDER BY doc)) FROM (
                SELECT to_jsonb(t)::text AS doc FROM "{table}" t
            ) AS records""")
                ).one()
            )
            for table in sorted(names)
        }


def verify_copy(name, engine, runtime, baseline):
    """使用 PostgreSQL 模板在临时库生成可读副本，验证后只回收该副本。"""
    assert (
        name.startswith("caseaxis_test_")
        and name == runtime.db.url.database == engine.url.database
    )
    runtime.db.dispose()
    engine.dispose()
    backup = "caseaxis_test_" + uuid4().hex
    manager = database(admin=True)
    try:
        with manager.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
            db.execute(text("SET statement_timeout = '45s'"))
            db.execute(text(f'CREATE DATABASE "{backup}" TEMPLATE "{name}"'))
            copy = database(backup, True)
            try:
                assert summary(copy, tables(copy, OLD)) == baseline
            finally:
                copy.dispose()
                assert backup.startswith("caseaxis_test_") and backup != name
                db.execute(text(f'DROP DATABASE "{backup}"'))
    finally:
        manager.dispose()


def verify_access(kit, accounts, confirmed, versions):
    lead, assistant, case, root, _, _ = kit
    for b in accounts.values():
        assert b.session().status_code == 200
    assert info(lead, case + "/ai-runs") == {"items": [], "total": 0}
    assert info(lead, root + "/facts/" + confirmed)["record"]["premise"]
    assert search(lead, root, view="entries")["total"] == 3
    assert (
        assistant.client.post(
            root + "/search", headers=assistant.headers, json={}
        ).status_code
        == 403
    )
    assert accounts["ops"].client.get(case).status_code == 404
    assert accounts["admin"].client.get(case).status_code == 404
    for path, (version, digest) in versions.items():
        assert row(lead, path)["file_version_id"] == version
        result = lead.client.get(path + "/original?file_version_id=" + version)
        assert (
            result.status_code == 200 and sha256(result.content).hexdigest() == digest
        )
        assert assistant.client.get(
            path + "/original?file_version_id=" + version
        ).status_code in (403, 404)


def test_upgrade_and_compatible_fallback(
    space, runtime, accounts, kit, evidence, monkeypatch
):
    name, engine = space
    lead, assistant, case, root, paths, _ = kit
    previous = tables(engine, OLD)
    assert "ai_run" not in previous
    claim = propose(lead, root, evidence[0], "核对模拟借条陈述")
    body = fact_input([claim["use"]])
    draft = post(
        lead, root + "/propositions/" + claim["id"] + "/facts", body, 1, expected=201
    )
    confirmed = post(
        lead,
        root + "/facts/" + draft["id"] + "/decisions",
        body | {"decision": "律师确认", "reason": "核对原文", "scope": "陈述事实"},
        1,
    )["id"]
    versions = {}
    for path in paths:
        original = row(lead, path)
        versions[path] = (original["file_version_id"], original["sha256"])
    assert len(versions) == 3
    verify_access(kit, accounts, confirmed, versions)

    # 故意跨升级保留一条旧扫描消息，业务服务恢复后再处理。
    files = FILES[:1]
    batch, pending = prepared(assistant, case, manifest(lead, files), files)
    submit(assistant, batch)
    assert row(lead, pending[0])["state"] == "SECURITY_CHECK"
    old = summary(engine, previous)
    assert old["account"][0] == 7 and old["file_version"][0] == 3
    assert old["case_audit"][0] > 0 and old["fact_version"][0] >= 2
    assert old["outbox_event"][0] == 4
    print(
        "升级前表数",
        len(old),
        "行数",
        {
            k: old[k][0]
            for k in (
                "account",
                "case_file",
                "case_audit",
                "file_version",
                "fact_version",
                "outbox_event",
            )
        },
    )
    verify_copy(name, engine, runtime, old)
    migrate(name, NEW)
    migrate(name, NEW)
    assert summary(engine, previous) == old
    additional = tables(engine, NEW) - previous
    assert {
        "ai_outbox",
        "ai_run",
        "usage_entry",
        "invocation_log",
        "ai_probe",
    } <= additional
    verify_access(kit, accounts, confirmed, versions)

    # 不启用 AI 也能登录、建案、接续待扫描文件、整理和回看。
    fresh = Browser(runtime, {"lead": lead.password}).sign_in()
    assert info(fresh, new(fresh))["status"] == "办理中"
    assert fresh.logout().status_code == 200
    assert worker.process_one(runtime)
    accepted = row(lead, pending[0])
    assert (
        accepted["state"] == "ACCEPTED"
        and accepted["sha256"] == sha256(files[0][1]).hexdigest()
    )
    versions[pending[0]] = (accepted["file_version_id"], accepted["sha256"])
    key = pending[0].rsplit("/", 1)[1]
    post(
        lead,
        pending[0] + "/source-check",
        {
            "file_version_id": accepted["file_version_id"],
            "reason": "升级后核对",
            "decision": "CHECKED",
        },
        accepted["revision"],
    )
    unit = make_unit(lead, root, key)
    review(lead, root, key, unit)
    verify_access(kit, accounts, confirmed, versions)

    # 仅无任务、无预留、无费用、无调用的临时库演练物理降级。
    preserved = summary(engine, previous)
    assert preserved["file_version"][0] == 4
    assert all(size == 0 for size, _ in summary(engine, additional).values())
    downgrade(engine, OLD)
    assert tables(engine, OLD) == previous and summary(engine, previous) == preserved
    verify_access(kit, accounts, confirmed, versions)
    resumed = summary(engine, previous)
    migrate(name, NEW)
    assert summary(engine, previous) == resumed
    assert all(size == 0 for size, _ in summary(engine, additional).values())
    verify_access(kit, accounts, confirmed, versions)
    print("再升级表增量", len(additional), "保留原件", len(versions))

    # 一旦已有任务和预留，改为关闭验收开关、保留结构。不能倒库丢失流水。
    with monkeypatch.context() as env:
        env.setenv("CASEAXIS_AI_FIXTURES", "1")
        enabled = Browser(runtime, {"lead": lead.password}).sign_in()
        receipt = sample(enabled, case)
        assert enabled.logout().status_code == 200
    original = summary(engine, additional)
    assert (
        original["ai_run"][0]
        == original["usage_entry"][0]
        == original["ai_outbox"][0]
        == 1
    )
    read_only = Browser(runtime, {"lead": lead.password}).sign_in()
    runs = case + "/ai-runs"
    run = runs + "/" + receipt["run_id"]
    snap = info(read_only, run)
    assert snap["state"] == "QUEUED" and snap["actions"] == []
    assert (
        read_only.client.post(
            run + "/cancel", headers=headers(read_only, snap["revision"]), json={}
        ).status_code
        == 404
    )
    assert (
        read_only.client.post(
            runs, headers=headers(read_only), json={"sample": "single", "version": 1}
        ).status_code
        == 404
    )
    assert info(read_only, case + "/ai-usage")["reserved"] == "1.000000"
    assert not worker.process_one(runtime)
    assert search(read_only, root, view="entries")["total"] == 3
    assert read_only.logout().status_code == 200
    migrate(name, NEW)
    assert summary(engine, additional) == original
    with monkeypatch.context() as env:
        env.setenv("CASEAXIS_AI_FIXTURES", "1")
        recovered = Browser(runtime, {"lead": lead.password}).sign_in()
        assert "cancel" in info(recovered, run)["actions"]
        data(
            recovered.client.post(
                run + "/cancel", headers=headers(recovered, snap["revision"]), json={}
            )
        )
        assert info(recovered, run)["state"] == "CANCELLED"
        assert info(recovered, case + "/ai-usage")["reserved"] == "0.000000"
        assert recovered.logout().status_code == 200
    assert summary(engine, additional)["invocation_log"][0] == 0

    # 从有真实人工历史和合成费用的 v10 升级，逐表比对旧列。
    import hashlib

    keep = [
        "account",
        "case_member",
        "case_grant",
        "file_version",
        "content_unit_version",
        "source_anchor",
        "fact_version",
        "ai_run",
        "work_unit",
        "usage_entry",
        "budget_hold",
        "ai_probe",
    ]
    with engine.connect() as db:
        cols = {
            t: db.scalars(
                text("""SELECT column_name FROM information_schema.columns
         WHERE table_schema='public' AND table_name=:t ORDER BY ordinal_position"""),
                {"t": t},
            ).all()
            for t in keep
        }

    def old_fields():
        with engine.connect() as db:
            return {
                table: hashlib.sha256(
                    str(
                        db.execute(
                            text(f"SELECT {','.join(names)} FROM {table} ORDER BY 1,2")
                        ).all()
                    ).encode()
                ).hexdigest()
                for table, names in cols.items()
            }

    def audit_history():
        # 验证旧事件逐条不变。回查本身会合法追加新的审计事件。
        with engine.connect() as db:
            return {
                sha256(row.encode()).digest()
                for row in db.scalars(
                    text("SELECT to_jsonb(e)::text FROM case_audit e")
                )
            }

    baseline = old_fields()
    history = audit_history()
    assert history
    migrate(name)
    migrate(name)
    assert old_fields() == baseline
    assert audit_history() == history
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM parse_input")) == 0
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM ai_run WHERE purpose='SAMPLE' AND sample IS NOT NULL"
                )
            )
            == 1
        )
    verify_access_parsing(kit, accounts, confirmed, versions)
    with monkeypatch.context() as env:
        env.setenv("CASEAXIS_PARSING", "0")
        assert not info(lead, case + "/parsing/options")["enabled"]
        assert info(lead, root + "/facts/" + confirmed)["record"]["premise"]
    assert history <= audit_history()
    with_checks = audit_history()
    downgrade(engine, NEW)
    assert old_fields() == baseline
    assert audit_history() == with_checks
    migrate(name)
    assert old_fields() == baseline
    assert audit_history() == with_checks


def verify_access_parsing(kit, accounts, confirmed, versions):
    b, assistant, case, root, _, _ = kit
    assert info(b, root + "/facts/" + confirmed)["record"]["premise"]
    assert search(b, root, view="entries")["total"] == 3
    assert info(b, case + "/parsing/options")["items"]
    assert assistant.client.get(case + "/parsing/options").status_code == 403
    assert accounts["ops"].client.get(case + "/parsing/options").status_code == 404
    for p, (version, expected) in versions.items():
        assert (
            sha256(
                b.client.get(p + "/original?file_version_id=" + version).content
            ).hexdigest()
            == expected
        )
