"""演练库真实消息通路自验。只允许本地合成案，不接受外部材料。"""

import argparse
import os
import time
from uuid import uuid4

from caseaxis import agent_flow as flow
from caseaxis import ai
from caseaxis.operations import digest
from caseaxis.runtime import Runtime
from sqlalchemy import text

from scripts.ai_stack import location, status_of


def wait(rt, rid, phases):
    for _ in range(100):
        with rt.db.connect() as db:
            row = db.execute(
                text("""SELECT phase,state,reason FROM agent_flow f JOIN ai_run r
                        ON r.id=f.run_id WHERE r.id=:id"""),
                {"id": rid},
            ).one()
            if row.phase in phases or row.state in ("FAILED", "BLOCKED", "CANCELLED"):
                print("phase", row.phase, row.state, row.reason, flush=True)
                return row.phase
        time.sleep(1)
    raise RuntimeError("演练超时，请核对工作进程。")


def interruptions(rt, p, sig):
    """只延迟新建测试运行的四张出站消息，固定在另两路完成时中断。"""
    for expected in ("PARTIAL_SUCCESS", "CANCELLED"):
        with rt.db.begin() as db:
            rid = flow.start(db, p, sig, uuid4(), uuid4())["run_id"]
            args = {"id": rid}
            delayed = db.execute(
                text("""UPDATE ai_outbox SET due_at=clock_timestamp()+interval '5 minutes'
                WHERE unit_id IN (SELECT id FROM work_unit WHERE run_id=:id AND shard>=2)"""),
                args,
            )
            assert delayed.rowcount == 4
        for _ in range(60):
            with rt.db.connect() as db:
                if (
                    db.scalar(text("SELECT completed FROM ai_run WHERE id=:id"), args)
                    == 2
                ):
                    break
            time.sleep(1)
        else:
            raise RuntimeError("未等到两路完成，请检查独立演练进程。")
        with rt.db.begin() as db:
            row = ai.run_row(db, rid)
            if expected == "CANCELLED":
                ai.control(
                    db, p, p["cid"], rid, "cancel", row.revision, uuid4(), uuid4()
                )
            else:
                db.execute(
                    text(
                        "UPDATE agent_flow SET deadline=clock_timestamp() WHERE run_id=:id"
                    ),
                    args,
                )
        wait(rt, rid, ["REVIEW"])
        with rt.db.connect() as db:
            row = ai.run_row(db, rid)
            assert (
                row.state == expected
                and row.completed == 2
                and not flow.flow(db, rid).batch_id
            )
            assert (
                db.scalar(
                    text("""SELECT count(*) FROM budget_account WHERE run_id=:id
                AND currency='SIM' AND settled=2 AND reserved=0"""),
                    args,
                )
                == 1
            )
            assert not db.scalar(
                text(
                    "SELECT count(*) FROM usage_entry WHERE run_id=:id AND meter='CNY'"
                ),
                args,
            )
            assert (
                db.scalar(
                    text(
                        "SELECT count(*) FROM invocation_log WHERE run_id=:id AND mode='simulation'"
                    ),
                    args,
                )
                == 2
            )
            assert not db.scalar(text("SELECT count(*) FROM legal_point_event"))
            print(expected, "2/6 已完成，未派发专项，SIM 已用 2、预占 0。", flush=True)


def run(*, with_interruptions=False):
    name, _ = location(True)
    if (
        name != "caseaxis_test_agent_lab"
        or os.environ.get("CASEAXIS_AI_FIXTURES") != "1"
        or not flow.enabled(name)
        or not __debug__
    ):
        raise RuntimeError("仅可在独立演练环境启用断言后执行。")
    status = status_of(True)
    if not status:
        raise RuntimeError("请先启动独立演练调度。")
    print("演练执行槽", status["slots"], flush=True)
    rt = Runtime(name)
    with rt.db.begin() as db:
        p = dict(
            db.execute(
                text("""SELECT c.id AS cid,f.firm_id AS firm,f.id AS mid,
               m.id AS member,f.account_id AS uid FROM case_file c JOIN firm_member f ON c.lead_id=f.id
               JOIN case_member m ON m.case_id=c.id AND m.membership_id=f.id AND m.active AND m.is_lead
               WHERE c.case_no='YH-2026-001'""")
            )
            .mappings()
            .one()
        )
        sig = digest(flow.plan(p["cid"], p["member"]))
        rid = flow.start(db, p, sig, uuid4(), uuid4())["run_id"]
    assert wait(rt, rid, ["APPROVAL"]) == "APPROVAL"
    with rt.db.begin() as db:
        r = ai.run_row(db, rid)
        f = flow.flow(db, rid)
        res = flow.decide(
            db,
            p,
            r,
            {"choice": "approve", "summary": digest([f.plan, f.targets, r.revision])},
            uuid4(),
            uuid4(),
            r.revision,
        )
        assert res["state"] == "WAITING"
    assert wait(rt, rid, ["REVIEW"]) == "REVIEW"
    with rt.db.begin() as db:
        r = ai.run_row(db, rid)
        assert r.completed == r.total == 8 and r.state == "SUCCEEDED"
        assert (
            db.scalar(
                text(
                    "select count(*) from invocation_log where run_id=:id and mode='simulation'"
                ),
                {"id": rid},
            )
            == 8
        )
        assert db.scalar(text("select count(*) from legal_point_event")) == 0
        assert (
            db.scalar(
                text(
                    "select count(*) from agent_branch where run_id=:id and quality='PASSED'"
                ),
                {"id": rid},
            )
            == 8
        )
        assert (
            db.scalar(
                text(
                    "select count(*) from usage_entry where run_id=:id AND meter='CNY'"
                ),
                {"id": rid},
            )
            == 0
        )
        assert (
            db.scalar(
                text(
                    "select count(distinct call_id) from usage_entry where run_id=:id AND meter='SIM' AND event='settle'"
                ),
                {"id": rid},
            )
            == 8
        )
        assert (
            db.scalar(
                text(
                    "select count(*) from agent_event where run_id=:id AND event='FOLLOWUP'"
                ),
                {"id": rid},
            )
            == 1
        )
        assert (
            db.scalar(
                text(
                    "select count(*) from budget_account where run_id=:id AND currency='SIM' and reserved=0 and settled=8"
                ),
                {"id": rid},
            )
            == 1
        )
        print("8/8 合成分支通过。单批专项，SIM 已用 8、预占 0，人民币与法宝流水 0。")
    if with_interruptions:
        interruptions(rt, p, sig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--interruptions", action="store_true", help="追加测试汇总截止与主办取消"
    )
    run(with_interruptions=parser.parse_args().interruptions)
