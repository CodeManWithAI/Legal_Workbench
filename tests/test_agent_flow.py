from uuid import uuid4

import pytest
from caseaxis import agent_flow as flow
from caseaxis import agent_graph as graph
from caseaxis import ai
from caseaxis import ai_dispatch as queue
from caseaxis.operations import digest
from caseaxis.protocol import Problem
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database.migrate import migrate
from tests.test_ai_dispatch import complete, route
from tests.test_ai_storage import create


@pytest.fixture(scope="module")
def lab(space, runtime):
    pytest.importorskip("langgraph.checkpoint.postgres")
    name, admin = space
    migrate(name, "v14_legal")
    with admin.begin() as db:
        actor = create(db)
        tables = db.scalars(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename!='alembic_version'"
            )
        ).all()

        def snapshot(c):
            return {
                t: c.scalar(
                    text(
                        f"""SELECT md5(string_agg(md5(to_jsonb(x)::text),'' ORDER BY md5(to_jsonb(x)::text))) FROM "{t}" x"""
                    )
                )
                for t in tables
            }

        before = snapshot(db)
    migrate(name, "v15_agents")
    graph.initialize(name)
    with admin.begin() as db:
        assert snapshot(db) == before and actor
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CASEAXIS_AGENT_LAB", "1")
        patch.setenv("CASEAXIS_AI_FIXTURES", "1")
        yield runtime


@pytest.fixture
def ctx(lab, space):
    with space[1].begin() as db:
        scope, cid, member = create(db)
    return dict(scope, cid=cid, member=member)


def start(db, p):
    k = uuid4()
    sig = digest(flow.plan(p["cid"], p["member"]))
    r = flow.start(db, p, sig, k, uuid4())
    assert flow.start(db, p, sig, k, uuid4()) == r
    with pytest.raises(Problem) as exc:
        flow.start(db, p, "other", k, uuid4())
    assert exc.value.status == 409
    return r["run_id"]


def drain(db, n):
    route(db)
    pending = [queue.claim(db, 2) for _ in range(min(2, n))]
    assert all(pending) and not queue.claim(db, 2)
    for i in range(n):
        complete(db, pending.pop(0))
        if i + 2 < n:
            pending.append(queue.claim(db, 2))
    flow.recover(db)


def decide(db, p, rid, choice):
    run = ai.run_row(db, rid)
    f = flow.flow(db, rid)
    assert f.phase == "APPROVAL"
    body = {"choice": choice, "summary": digest([f.plan, f.targets, run.revision])}
    key = uuid4()
    result = flow.decide(db, p, run, body, key, uuid4(), run.revision)
    assert result == flow.decide(
        db, p, ai.run_row(db, rid), body, key, uuid4(), run.revision
    )
    flow.recover(db)


@pytest.mark.parametrize("choice", ["approve", "skip"])
def test_cycle(lab, ctx, choice):
    with lab.db.begin() as db:
        rid = start(db, ctx)
        drain(db, 6)
    with lab.db.begin() as db:
        decide(db, ctx, rid, choice)
        if choice == "approve":
            assert flow.flow(db, rid).batch_id
            drain(db, 2)
        flow.recover(db)
        r = ai.run_row(db, rid)
        assert r.state == "SUCCEEDED" and r.completed == r.total == (
            8 if choice == "approve" else 6
        )
        assert flow.flow(db, rid).phase == "REVIEW"
        assert db.scalar(text("select count(*) from legal_point_event")) == 0
        assert (
            db.scalar(
                text("select reserved from budget_account where run_id=:r"), {"r": rid}
            )
            == 0
        )
        unit = db.scalar(
            text("select unit_id from agent_branch where run_id=:r limit 1"), {"r": rid}
        )
        flow.review(
            db,
            ctx,
            r,
            {"unit_id": str(unit), "decision": "return", "reason": "需要补证"},
            uuid4(),
            uuid4(),
            r.revision,
        )
        assert (
            db.scalar(
                text("SELECT count(*) FROM agent_review WHERE run_id=:r"), {"r": rid}
            )
            == 1
        )
        other = start(db, ctx)
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(
                text("""INSERT INTO agent_branch(run_id,unit_id,phase,skill,packet)
            VALUES(:r,:u,'INITIAL','X','{}')"""),
                {"r": other, "u": unit},
            )
        ai.stop(db, ai.run_row(db, other), "CANCELLED", "CANCELLED")


def test_checkpoint_rollback(lab, ctx):
    with lab.db.begin() as db:
        rid = start(db, ctx)
        route(db)
        for _ in range(6):
            complete(db, queue.claim(db, 8))
    with lab.db.connect() as db:
        flow.recover(db)
        assert flow.flow(db, rid).phase == "APPROVAL"
        db.rollback()
    with lab.db.begin() as db:
        flow.recover(db)
        decide(db, ctx, rid, "skip")
        assert ai.run_row(db, rid).completed == 6
