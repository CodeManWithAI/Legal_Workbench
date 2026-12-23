"""V0.6-3 故障与恢复。所有数据仅在隔离库事务中构造，不连接供应商。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from caseaxis import agent_flow as flow
from caseaxis import ai
from caseaxis import ai_billing as billing
from caseaxis import ai_dispatch as queue
from caseaxis.operations import digest
from caseaxis.protocol import Problem
from sqlalchemy import event, text

from tests import test_agent_flow
from tests.test_agent_flow import decide, drain, start
from tests.test_ai_dispatch import complete, route
from tests.test_ai_storage import create

lab = test_agent_flow.lab
ctx = test_agent_flow.ctx


def count(db, table, rid):
    return db.scalar(text(f"SELECT count(*) FROM {table} WHERE run_id=:r"), {"r": rid})


def balance(db, rid):
    return tuple(
        db.execute(
            text("""SELECT reserved,settled FROM budget_account
               WHERE run_id=:r"""),
            {"r": rid},
        ).one()
    )


def control(db, p, rid, command):
    rev = ai.run_row(db, rid).revision
    return ai.control(db, p, p["cid"], rid, command, rev, uuid4(), uuid4())


def begin_call(db):
    lease = queue.claim(db)
    spec = queue.begin(db, lease)
    assert spec
    return lease, {
        "call": spec["call"],
        "model": spec["model"],
        "usage": {"input_tokens": 13},
        "reason": None,
        "elapsed_ms": 3,
    }


@pytest.mark.parametrize("target", ["budget_hold", "ai_outbox", "case_audit"])
def test_atomic_acceptance(lab, ctx, target):
    tables = (
        "ai_run",
        "ai_run_event",
        "agent_flow",
        "agent_event",
        "agent_branch",
        "retrieval_pack",
        "work_unit",
        "work_input",
        "ai_outbox",
        "usage_entry",
        "budget_hold",
        "budget_account",
        "case_audit",
    )

    def totals(db):
        return {t: db.scalar(text(f"SELECT count(*) FROM {t}")) for t in tables}

    def interrupt(conn, cursor, statement, parameters, context, executemany):
        if statement.strip().startswith("INSERT INTO " + target):
            raise RuntimeError("模拟写入中断")

    with lab.db.connect() as db:
        before = totals(db)
        key = uuid4()
        sig = digest(flow.plan(ctx["cid"], ctx["member"]))
        event.listen(db, "after_cursor_execute", interrupt)
        with pytest.raises(RuntimeError, match="模拟写入中断"), db.begin_nested():
            flow.start(db, ctx, sig, key, uuid4())
        event.remove(db, "after_cursor_execute", interrupt)
        assert totals(db) == before
        res = flow.start(db, ctx, sig, key, uuid4())
        assert flow.start(db, ctx, sig, key, uuid4()) == res
        assert balance(db, res["run_id"]) == (6, 0)
        assert len(queue.outgoing(db)) == 6


def test_shared_slots_case_and_review_isolation(lab, ctx, space):
    with space[1].begin() as admin:
        scope, cid, member = create(admin)
    other = dict(scope, cid=cid, member=member)
    with lab.db.connect() as db:
        a, b = start(db, ctx), start(db, other)
        with pytest.raises(Problem) as denied:
            control(db, ctx, b, "cancel")
        assert denied.value.status == 404
        route(db)
        active = [queue.claim(db, 8) for _ in range(8)]
        assert all(active) and not queue.claim(db, 8)
        for rid in (a, b):
            assert (
                db.scalar(
                    text("""SELECT count(*) FROM work_unit
                WHERE run_id=:r AND state='RUNNING'"""),
                    {"r": rid},
                )
                == 4
            )
        for lease in active:
            complete(db, lease)
        for _ in range(4):
            complete(db, queue.claim(db, 8))
        flow.recover(db)
        assert not queue.claim(db, 8)
        decide(db, ctx, a, "skip")
        decide(db, other, b, "skip")
        unit = db.scalar(
            text("SELECT unit_id FROM agent_branch WHERE run_id=:r LIMIT 1"), {"r": b}
        )
        run = ai.run_row(db, a)
        with pytest.raises(Problem) as denied:
            flow.review(
                db,
                ctx,
                run,
                {"unit_id": str(unit), "decision": "accept", "reason": "已核对原文"},
                uuid4(),
                uuid4(),
                run.revision,
            )
        assert denied.value.status == 404
        for rid in (a, b):
            assert count(db, "agent_review", rid) == 0
            assert balance(db, rid) == (0, 6)
            assert (
                db.scalar(
                    text("""SELECT count(*) FROM work_unit u JOIN work_attempt t
               ON u.id=t.unit_id WHERE u.run_id=:r AND u.ready_at<=u.queued_at
               AND u.queued_at<=t.started_at AND t.started_at<=u.finished_at"""),
                    {"r": rid},
                )
                == 6
            )


def test_budget_resume_once_and_return_is_not_dispatch(lab, ctx):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        drain(db, 6)
        db.execute(
            text("UPDATE budget_account SET ceiling=7 WHERE run_id=:r"), {"r": rid}
        )
        decide(db, ctx, rid, "approve")
        run = ai.run_row(db, rid)
        assert (run.state, run.reason) == ("BLOCKED", "BUDGET")
        assert not flow.flow(db, rid).batch_id and not queue.outgoing(db)
        assert count(db, "agent_branch", rid) == 6 and balance(db, rid) == (0, 6)
        db.execute(
            text("UPDATE budget_account SET ceiling=8 WHERE run_id=:r"), {"r": rid}
        )
        control(db, ctx, rid, "resume")
        flow.recover(db)
        batch = flow.flow(db, rid).batch_id
        assert batch and balance(db, rid) == (2, 6)
        drain(db, 2)
        unit = db.scalar(
            text("""SELECT unit_id FROM agent_branch WHERE run_id=:r
                           AND phase='FOLLOWUP' LIMIT 1"""),
            {"r": rid},
        )
        for decision, reason in (("accept", "已核对原文"), ("return", "需要补证")):
            run = ai.run_row(db, rid)
            flow.review(
                db,
                ctx,
                run,
                {"unit_id": str(unit), "decision": decision, "reason": reason},
                uuid4(),
                uuid4(),
                run.revision,
            )
        for _ in range(2):
            flow.recover(db)
        assert (
            count(db, "agent_review", rid) == 2 and count(db, "agent_branch", rid) == 8
        )
        assert flow.flow(db, rid).batch_id == batch and not queue.outgoing(db)
        assert balance(db, rid) == (0, 8)
        assert not db.scalar(text("SELECT count(*) FROM legal_point_event"))


def test_cancel_keeps_unconfirmed_cost_but_ignores_old_callback(lab, ctx):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        route(db)
        complete(db, queue.claim(db))
        lease, report = begin_call(db)
        billing.adjust(
            db, ai.run_row(db, rid), "pending-charge", "pending", 1, report["call"]
        )
        # 第二路未手动登记待核，第三路仅领取，尚未调用。
        other, late = begin_call(db)
        claimed = queue.claim(db)
        assert claimed
        control(db, ctx, rid, "cancel")
        assert not queue.begin(db, claimed)
        assert balance(db, rid) == (2, 1)
        pending = db.execute(
            text("""SELECT call_id,amount FROM usage_entry WHERE run_id=:r
              AND meter='SIM' AND event='pending'"""),
            {"r": rid},
        ).all()
        assert len(pending) == 2
        assert {str(p.call_id): p.amount for p in pending} == {
            report["call"]: 1,
            late["call"]: 1,
        }
        assert (
            db.scalar(
                text("""SELECT count(*) FROM budget_hold WHERE run_id=:r
                    AND pending=2 AND remaining=2"""),
                {"r": rid},
            )
            == 3
        )
        for _ in range(2):
            assert not queue.finish(db, lease, report)
            assert not queue.finish(db, other, late)
            flow.recover(db)
        assert not queue.claim(db) and not queue.outgoing(db)
        assert ai.run_row(db, rid).state == "CANCELLED"
        assert balance(db, rid) == (2, 1)
        assert (
            db.scalar(
                text("""SELECT count(*) FROM usage_entry WHERE run_id=:r
            AND event='usage' AND call_id=:c"""),
                {"r": rid, "c": report["call"]},
            )
            == 1
        )
        assert (
            db.scalar(
                text("""SELECT count(*) FROM agent_branch WHERE run_id=:r
            AND finding IS NOT NULL"""),
                {"r": rid},
            )
            == 1
        )
        with pytest.raises(Problem) as exc:
            control(db, ctx, rid, "resume")
        assert exc.value.status == 409


def test_retry_single_branch_and_ignore_expired_generation(lab, ctx):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        route(db)
        lease = queue.claim(db)
        for _ in range(5):
            complete(db, queue.claim(db))
        db.execute(
            text("UPDATE work_attempt SET lease_until=now() WHERE lease_id=:l"),
            {"l": lease},
        )
        assert queue.recover(db) == 1
        db.execute(text("UPDATE ai_outbox SET due_at=now() WHERE state='ready'"))
        route(db)
        complete(db, queue.claim(db))
        assert not queue.begin(db, lease)
        flow.recover(db)
        assert balance(db, rid) == (0, 6)
        assert count(db, "invocation_log", rid) == 6
        assert (
            db.scalar(
                text("""SELECT count(*) FROM usage_entry WHERE run_id=:r
               AND event='settle'"""),
                {"r": rid},
            )
            == 6
        )
        assert (
            db.scalar(
                text("""SELECT count(*) FROM work_unit WHERE run_id=:r
               AND active_attempt_no=1 AND accepted_result_id IS NOT NULL"""),
                {"r": rid},
            )
            == 5
        )
        assert flow.flow(db, rid).phase == "APPROVAL"


def test_started_but_missing_receipt_requires_reconciliation(lab, ctx):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        route(db)
        lease, report = begin_call(db)
        db.execute(
            text("UPDATE work_attempt SET lease_until=now() WHERE lease_id=:l"),
            {"l": lease},
        )
        assert queue.recover(db) == 1 and queue.recover(db) == 0
        assert not queue.finish(db, lease, report)
        flow.recover(db)
        run = ai.run_row(db, rid)
        assert (run.state, run.reason) == ("BLOCKED", "PENDING_COST")
        assert not queue.outgoing(db) and not queue.claim(db)
        assert balance(db, rid) == (1, 0)
        assert (
            db.scalar(
                text("""SELECT count(*) FROM budget_hold WHERE run_id=:r
                 AND pending=1 AND remaining=1"""),
                {"r": rid},
            )
            == 3
        )
        with pytest.raises(Problem) as denied:
            control(db, ctx, rid, "resume")
        assert denied.value.status == 409


@pytest.mark.parametrize("cause", ["revoked", "trash", "stale", "handover"])
def test_forbid_result_and_continuation_after_loss_of_scope(lab, ctx, space, cause):
    # 管理连接仅用于模拟隔离数据变更，退出事务自动回滚。
    with space[1].connect() as db:
        rid = start(db, ctx)
        route(db)
        lease, report = begin_call(db)
        if cause == "revoked":
            db.execute(text("UPDATE account SET active=false WHERE id=:uid"), ctx)
        elif cause == "trash":
            ai.audit(db, ai.run_row(db, rid), "case_trash", uuid4())
        elif cause == "handover":
            # 即使同一主办后来重新接手，原任期的回调也不得生效。
            db.execute(
                text(
                    "UPDATE case_member SET active=false,ended_at=now() WHERE id=:member"
                ),
                ctx,
            )
            db.execute(
                text("""INSERT INTO case_member(firm_id,case_id,membership_id,is_lead,case_role)
                     VALUES(:firm,:cid,:mid,true,'lead')"""),
                ctx,
            )
        else:
            db.execute(
                text("""UPDATE retrieval_pack SET manifest='{}'
                 WHERE id=:p"""),
                {"p": flow.flow(db, rid).pack_id},
            )
        assert not queue.finish(db, lease, report)
        assert not queue.claim(db) and not queue.outgoing(db)
        flow.recover(db)
        run = ai.run_row(db, rid)
        assert run.state == "BLOCKED" and run.reason == (
            "STALE" if cause == "stale" else "REVOKED"
        )
        assert not run.completed and not flow.flow(db, rid).batch_id
        with pytest.raises(Problem) as denied:
            control(db, ctx, rid, "resume")
        assert denied.value.status in (404, 409)


@pytest.mark.parametrize("reason", ["QUALITY", "deadline"])
def test_partial_coverage_no_second_investigation(lab, ctx, reason):
    with lab.db.connect() as db:
        rid = start(db, ctx)
        route(db)
        for _ in range(5):
            complete(db, queue.claim(db))
        if reason == "QUALITY":
            complete(db, queue.claim(db), "QUALITY")
        else:
            lease, report = begin_call(db)
            db.execute(
                text("UPDATE agent_flow SET deadline=now() WHERE run_id=:r"), {"r": rid}
            )
        flow.recover(db)
        if reason == "deadline":
            assert balance(db, rid) == (1, 5)
            assert not queue.finish(db, lease, report)
            assert balance(db, rid) == (1, 5)
        run = ai.run_row(db, rid)
        f = flow.flow(db, rid)
        assert run.state == "PARTIAL_SUCCESS" and run.completed == 5
        assert f.phase == "REVIEW" and not f.targets and not f.batch_id
        assert (
            db.scalar(
                text("""SELECT count(*) FROM agent_branch WHERE run_id=:r
                AND quality='UNCOVERED' AND finding IS NULL"""),
                {"r": rid},
            )
            == 1
        )
        assert not queue.claim(db) and not queue.outgoing(db)
        assert not db.scalar(
            text("""SELECT count(*) FROM usage_entry
              WHERE run_id=:r AND meter='CNY'"""),
            {"r": rid},
        )


def concurrent_pair(lab, command, inputs):
    """在两个独立连接中同时发起，失败的事务须先回滚再检查业务结果。"""
    barrier = Barrier(2)

    def submit(item):
        try:
            with lab.db.begin() as db:
                barrier.wait(timeout=10)
                return command(db, item)
        except Problem as exc:
            return exc

    with ThreadPoolExecutor(2) as workers:
        futures = [workers.submit(submit, i) for i in inputs]
        return [f.result(timeout=30) for f in futures]


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_start_once_at_case_limit(lab, ctx, same_key):
    with lab.db.begin() as db:
        db.execute(
            text("""INSERT INTO budget_account(firm_id,case_id,level,currency,period_key,ceiling)
                VALUES(:firm,:cid,'case','SIM',to_char(now(),'YYYY-MM'),6)"""),
            ctx,
        )
    signature = digest(flow.plan(ctx["cid"], ctx["member"]))
    key = uuid4()

    def submit(db, k):
        return flow.start(db, ctx, signature, k, uuid4())

    results = concurrent_pair(lab, submit, [key, key if same_key else uuid4()])
    accepted = [r for r in results if isinstance(r, dict)]
    if same_key:
        assert len(accepted) == 2 and accepted[0] == accepted[1]
    else:
        assert len(accepted) == 1
        assert [(e.status, e.code) for e in results if isinstance(e, Problem)] == [
            (409, "QUOTA_EXCEEDED")
        ]
    rid = accepted[0]["run_id"]
    with lab.db.begin() as db:
        assert (
            db.scalar(text("SELECT count(*) FROM ai_run WHERE case_id=:cid"), ctx) == 1
        )
        assert (
            db.scalar(
                text("""SELECT count(*) FROM case_audit WHERE case_id=:cid
            AND action='ai_submit' AND outcome='ok'"""),
                ctx,
            )
            == 1
        )
        assert (
            count(db, "agent_branch", rid) == 6 and count(db, "budget_hold", rid) == 3
        )
        assert balance(db, rid) == (6, 0)
        assert (
            db.scalar(
                text("""SELECT count(*) FROM budget_account WHERE firm_id=:firm
                   AND currency='SIM' AND reserved=6"""),
                ctx,
            )
            == 3
        )
        assert len(queue.outgoing(db)) == 6
        control(db, ctx, rid, "cancel")
        assert balance(db, rid) == (0, 0)


def test_two_runs_one_budget_and_distinct_receipts(lab, ctx):
    """同案两份计划使用相同批准键，回执按运行隔离，共享额度只能派出一批。"""
    key = uuid4()
    with lab.db.begin() as db:
        plans = []
        for _ in range(2):
            rid = start(db, ctx)
            drain(db, 6)
            f = flow.flow(db, rid)
            rev = ai.run_row(db, rid).revision
            body = {"choice": "approve", "summary": digest([f.plan, f.targets, rev])}
            plans.append((rid, body, rev))
        db.execute(
            text("""UPDATE budget_account SET ceiling=14 WHERE case_id=:cid
                           AND level='case' AND currency='SIM'"""),
            ctx,
        )

    def approve(db, plan):
        rid, body, rev = plan
        run = ai.run_row(db, rid)
        receipt = flow.decide(db, ctx, run, body, key, uuid4(), rev)
        flow.advance(db, ai.run_row(db, rid))
        return receipt

    receipts = concurrent_pair(lab, approve, plans)
    with lab.db.begin() as db:
        for (rid, body, rev), receipt in zip(plans, receipts, strict=True):
            run = ai.run_row(db, rid)
            assert receipt["run_id"] == rid
            assert flow.decide(db, ctx, run, body, key, uuid4(), rev) == receipt
        rows = {ai.run_row(db, rid).state: rid for rid, _, _ in plans}
        assert set(rows) == {"QUEUED", "BLOCKED"}
        active, blocked = rows["QUEUED"], rows["BLOCKED"]
        assert flow.flow(db, active).batch_id and not flow.flow(db, blocked).batch_id
        assert balance(db, active) == (2, 6) and balance(db, blocked) == (0, 6)
        assert (
            count(db, "agent_branch", active) == 8
            and count(db, "agent_branch", blocked) == 6
        )
        assert ai.run_row(db, blocked).reason == "BUDGET"
        assert (
            db.scalar(
                text("""SELECT reserved+settled FROM budget_account
              WHERE case_id=:cid AND level='case' AND currency='SIM'"""),
                ctx,
            )
            == 14
        )
        assert len(queue.outgoing(db)) == 2
        control(db, ctx, active, "cancel")
        control(db, ctx, blocked, "cancel")
        assert balance(db, active) == balance(db, blocked) == (0, 6)


@pytest.mark.parametrize("same_key", [True, False])
def test_concurrent_approval_one_batch(lab, ctx, same_key):
    with lab.db.begin() as db:
        rid = start(db, ctx)
        drain(db, 6)
        f = flow.flow(db, rid)
        rev = ai.run_row(db, rid).revision
        body = {"choice": "approve", "summary": digest([f.plan, f.targets, rev])}
    key = uuid4()

    def submit(db, k):
        run = ai.run_row(db, rid)
        return flow.decide(db, ctx, run, body, k, uuid4(), rev)

    results = concurrent_pair(lab, submit, [key, key if same_key else uuid4()])
    if same_key:
        assert isinstance(results[0], dict) and results[0] == results[1]
    else:
        assert sorted(e.status if isinstance(e, Problem) else 200 for e in results) == [
            200,
            412,
        ]
    with lab.db.begin() as db:
        flow.recover(db)
        flow.recover(db)
        assert flow.flow(db, rid).batch_id and count(db, "agent_branch", rid) == 8
        drain(db, 2)
        assert balance(db, rid) == (0, 8)
        assert ai.run_row(db, rid).state == "SUCCEEDED"
