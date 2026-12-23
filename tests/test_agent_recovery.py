import pytest
from caseaxis import agent_flow as flow
from caseaxis import agent_registry as reg
from caseaxis import ai
from caseaxis import ai_dispatch as q
from sqlalchemy import text

from tests import test_agent_flow
from tests.test_agent_flow import drain, start
from tests.test_ai_dispatch import complete, route

ctx = test_agent_flow.ctx
lab = test_agent_flow.lab


def test_coverage_and_currency(lab, ctx, monkeypatch):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        real = reg.simulate

        def mixed(p, sources):
            if p["skill"] == "C03":
                return {"status": "EMPTY", "complete": True, "searched": p["sources"]}
            if p["skill"] == "C10":
                return {"status": "MISSING"}
            result = real(p, sources)
            if p["skill"] == "C05":
                result["difference"] = 9999
            return result

        monkeypatch.setattr(reg, "simulate", mixed)
        drain(db, 6)
        assert ai.run_row(db, rid).state == "PARTIAL_SUCCESS"
        assert flow.flow(db, rid).phase == "REVIEW"
        rows = dict(
            db.execute(
                text("SELECT skill,quality FROM agent_branch WHERE run_id=:r"),
                {"r": rid},
            ).all()
        )
        assert (
            rows["C03"] == "EMPTY"
            and rows["C10"] == "MISSING"
            and rows["C05"] == "REJECTED"
        )
        assert (
            db.scalar(
                text(
                    "select count(*) from usage_entry where run_id=:r AND meter='CNY'"
                ),
                {"r": rid},
            )
            == 0
        )
        assert (
            db.scalar(
                text(
                    "select count(*) from budget_account where run_id=:r and currency='SIM'"
                ),
                {"r": rid},
            )
            == 1
        )
        assert not db.scalar(
            text(
                "select count(*) from agent_branch where run_id=:r and quality!='PASSED' and finding is not null"
            ),
            {"r": rid},
        )


def test_stale_graph_and_deadline(lab, ctx, space):
    with space[1].connect() as db:
        rid = start(db, ctx)
        route(db)
        complete(db, q.claim(db))
        db.execute(
            text("UPDATE agent_flow SET deadline=now() WHERE run_id=:r"), {"r": rid}
        )
        flow.recover(db)
        run = ai.run_row(db, rid)
        assert run.state == "PARTIAL_SUCCESS" and run.failed == 5
        assert not q.claim(db)
        other = start(db, ctx)
        db.execute(
            text("UPDATE agent_flow SET graph_version='missing' where run_id=:r"),
            {"r": other},
        )
        assert not q.outgoing(db)
        assert ai.run_row(db, other).state == "BLOCKED"


def test_unknown_cost(lab, ctx):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        route(db)
        lease = q.claim(db)
        assert q.begin(db, lease)
        db.execute(
            text("UPDATE work_attempt SET lease_until=now() WHERE lease_id=:l"),
            {"l": lease},
        )
        q.recover(db)
        assert ai.run_row(db, rid).reason == "PENDING_COST"
        assert not q.outgoing(db)
        assert (
            db.scalar(
                text("select sum(pending) from budget_hold where run_id=:r"), {"r": rid}
            )
            == 3
        )
        assert not q.recover(db)


def test_persisted_approval_and_mixed_requests(lab, ctx):
    from uuid import uuid4

    from caseaxis.operations import digest
    from caseaxis.protocol import Problem

    with lab.db.begin() as db:
        rid = start(db, ctx)
        drain(db, 6)
        run = ai.run_row(db, rid)
        f = flow.flow(db, rid)
        body = {
            "choice": "approve",
            "summary": digest([f.plan, f.targets, run.revision]),
        }
        flow.decide(db, ctx, run, body, uuid4(), uuid4(), run.revision)
        with pytest.raises(Problem):
            flow.decide(
                db,
                ctx,
                ai.run_row(db, rid),
                {**body, "choice": "skip"},
                uuid4(),
                uuid4(),
                run.revision,
            )
    with lab.db.connect() as db:
        flow.recover(db)
        assert flow.flow(db, rid).phase == "FOLLOWUP"
        db.rollback()
    with lab.db.begin() as db:
        flow.recover(db)
        batch = flow.flow(db, rid).batch_id
        drain(db, 2)
        assert flow.flow(db, rid).batch_id == batch and ai.run_row(db, rid).total == 8


@pytest.mark.parametrize("locked", [False, True])
def test_late_initial_receipt(lab, ctx, locked):
    from uuid import uuid4

    from caseaxis.operations import digest
    from caseaxis.protocol import Problem

    from tests.test_agent_faults import begin_call

    with lab.db.connect() as db:
        rid = start(db, ctx)
        route(db)
        lease, report = begin_call(db)
        for _ in range(5):
            complete(db, q.claim(db))
        db.execute(
            text("UPDATE agent_flow SET deadline=now() WHERE run_id=:r"), {"r": rid}
        )
        flow.recover(db)
        before = ai.run_row(db, rid)
        f = flow.flow(db, rid)
        assert f.phase == "APPROVAL" and before.failed == 1
        body = {
            "choice": "approve",
            "summary": digest([f.plan, f.targets, before.revision]),
        }
        if locked:
            flow.decide(db, ctx, before, body, uuid4(), uuid4(), before.revision)
        for _ in range(2):
            q.finish(db, lease, report)
        run = ai.run_row(db, rid)
        assert run.completed == (5 if locked else 6)
        assert (
            db.scalar(
                text("select settled from budget_account where run_id=:r"), {"r": rid}
            )
            == run.completed
        )
        if not locked:
            with pytest.raises(Problem) as old:
                flow.decide(db, ctx, run, body, uuid4(), uuid4(), before.revision)
            assert old.value.status == 412
            assert flow.flow(db, rid).phase == "APPROVAL"
        else:
            flow.recover(db)
            assert flow.flow(db, rid).phase == "FOLLOWUP"
            assert ai.run_row(db, rid).total == 8


def test_one_withdrawn_skill(lab, ctx, monkeypatch):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        monkeypatch.setattr(reg, "ACTIVE", reg.ACTIVE - {"C03"})
        route(db)
        assert not q.begin(db, q.claim(db))
        for _ in range(5):
            complete(db, q.claim(db))
        flow.recover(db)
        assert ai.run_row(db, rid).completed == 5
        assert (
            db.scalar(
                text(
                    "select quality from agent_branch where run_id=:r and skill='C03'"
                ),
                {"r": rid},
            )
            == "UNCOVERED"
        )
        assert (
            db.scalar(
                text("select count(*) from invocation_log where run_id=:r"), {"r": rid}
            )
            == 5
        )
