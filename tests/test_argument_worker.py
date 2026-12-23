"""AR08、09。在隔离库用合成回执验证派发、取消、恢复、权限和三层账本。"""

import json
from uuid import uuid4

import pytest
from caseaxis import argument_scope as scope
from caseaxis import argument_worker as worker
from sqlalchemy import text

from tests.test_argument_amounts import ROUTE, result
from tests.test_arguments import db19, enable, ready  # noqa: F401
from tests.test_case_commands import data, info, new
from tests.test_case_team import post
from tests.test_reasoning import fail


@pytest.fixture
def job(accounts, monkeypatch):
    b = accounts["lead"]
    case = new(b)
    req = ready(b, case) | {"route_id": "local-verified"}
    path = case + "/organization/arguments"
    monkeypatch.setattr(scope, "local_route", lambda: dict(ROUTE))
    plan = post(b, path + "/plans", req, None, expected=201)
    assert plan["can_start"] and plan["steps"][0]["phase"] == "draft", plan["blockers"]
    request = {"plan_id": plan["plan_id"], "digest": plan["digest"], "confirmed": True}
    key = uuid4()
    run = post(b, path + "/runs", request, None, key=key, expected=202)
    assert post(b, path + "/runs", request, None, key=key, expected=202) == run
    fail(b, path + "/runs", request, 409)
    return b, case, path + "/runs/" + run["id"], run


def execute(rt, func, *args):
    with rt.db.begin() as db:
        return func(db, *args)


def expire(admin, lease):
    with admin.begin() as db:
        db.execute(
            text(
                "UPDATE work_attempt SET lease_until=now()-interval '1 second' WHERE lease_id=:l"
            ),
            {"l": lease},
        )


def reply(sent):
    _, packet, route, _ = sent
    return result(packet, route, "交付仍需核对。")


def test_recovery(job, runtime, db19):  # noqa: F811
    b, _, path, run = job
    assert info(b, path.rsplit("/", 1)[0] + "?limit=1")["total"] == 1
    ctl = path + "/control"
    fail(b, ctl, {"action": "pause", "reason": "核对"}, 412, 9)
    pause = post(b, ctl, {"action": "pause", "reason": "核对"}, 1, expected=202)
    assert not execute(runtime, worker.claim)
    post(
        b, ctl, {"action": "resume", "reason": "继续"}, pause["revision"], expected=202
    )
    old = execute(runtime, worker.claim)
    expire(db19, old[1])
    assert not execute(runtime, worker.claim)
    job2 = execute(runtime, worker.claim)
    assert job2 and old != job2
    assert not execute(runtime, worker.dispatch, *old)
    sent = execute(runtime, worker.dispatch, *job2)
    assert not execute(runtime, worker.dispatch, *job2)
    for _ in range(2):
        execute(runtime, worker.finish, *job2, sent[0], reply(sent))
    detail = info(b, path + "?after_seq=1")
    assert detail["events"][0]["seq"] == 2
    assert detail["state"] == "AWAITING_REVIEW" and len(detail["parts"]) == 1
    assert not detail["can_approve"] and detail["costs"]["usage"] == {
        "input_tokens": 2300,
        "output_tokens": 625,
    }
    assert info(b, path + "/sources/L01")["kind"] == "law"
    assert b.client.get(path + "/sources/E02").status_code == 404
    with db19.connect() as db:
        aid = db.scalar(
            text("SELECT ai_run_id FROM argument_run WHERE id=:id"), {"id": run["id"]}
        )
        for table, n in (("budget_hold", 3), ("invocation_log", 1), ("work_result", 1)):
            if table == "work_result":
                assert (
                    db.scalar(
                        text(
                            "SELECT count(*) FROM work_result w JOIN work_unit u ON u.id=w.unit_id WHERE u.run_id=:r"
                        ),
                        {"r": aid},
                    )
                    == n
                )
            else:
                assert (
                    db.scalar(
                        text(f"SELECT count(*) FROM {table} WHERE run_id=:r"),
                        {"r": aid},
                    )
                    == n
                )
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM usage_entry WHERE run_id=:r AND event='settle'"
                ),
                {"r": aid},
            )
            == 1
        )


def test_pending(job, runtime, db19):  # noqa: F811
    b, _, path, _ = job
    work = execute(runtime, worker.claim)
    sent = execute(runtime, worker.dispatch, *work)
    expire(db19, work[1])
    assert not execute(runtime, worker.claim)
    assert info(b, path)["state"] == "PENDING_COST"
    assert not execute(runtime, worker.claim)
    execute(runtime, worker.finish, *work, sent[0], reply(sent))
    report = info(b, path)
    assert not report["parts"] and report["state"] == "BLOCKED"
    assert report["costs"]["usage"]["input_tokens"] == 2300


def test_cancel_after_send(job, runtime):
    b, _, path, _ = job
    work = execute(runtime, worker.claim)
    sent = execute(runtime, worker.dispatch, *work)
    post(
        b,
        path + "/control",
        {"action": "cancel", "reason": "取消"},
        info(b, path)["revision"],
        expected=202,
    )
    execute(runtime, worker.finish, *work, sent[0], reply(sent))
    report = info(b, path)
    assert report["state"] == "CANCELLED" and not report["parts"]
    assert report["costs"]["usage"]["output_tokens"] == 625


def test_handover_after_send(job, runtime, accounts, db19):  # noqa: F811
    b, c, path, run = job
    work = execute(runtime, worker.claim)
    sent = execute(runtime, worker.dispatch, *work)
    s = accounts["successor"]
    post(
        b,
        c + "/handover",
        {"new_lead_id": data(s.session())["membership_id"], "reason": "合成交接"},
        info(b, c)["revision"],
        "handover",
    )
    execute(runtime, worker.finish, *work, sent[0], reply(sent))
    assert b.client.get(path).status_code in (403, 404)
    assert s.client.get(path).status_code == 404
    with db19.connect() as db:
        assert (
            db.scalar(
                text("SELECT state FROM argument_run WHERE id=:id"), {"id": run["id"]}
            )
            == "STALE"
        )
        assert not db.scalar(
            text("SELECT 1 FROM argument_part WHERE run_id=:id"), {"id": run["id"]}
        )


@pytest.mark.parametrize("changed", ["route", "prompt"])
def test_route_changes(job, runtime, monkeypatch, changed):
    b, _, path, _ = job
    if changed == "prompt":
        monkeypatch.setitem(worker.roles.VERSIONS, "draft", "C18.draft.4")
    else:
        monkeypatch.setattr(
            scope, "local_route", lambda: ROUTE | {"version": "changed"}
        )
    assert execute(runtime, worker.claim)
    with runtime.db.begin() as db:
        row = db.execute(
            text("""SELECT r.id,a.lease_id FROM argument_run r JOIN work_unit u ON u.run_id=r.ai_run_id
           JOIN work_attempt a ON a.unit_id=u.id WHERE r.id=:id"""),
            {"id": path.split("/")[-1]},
        ).one()
    assert not execute(runtime, worker.dispatch, *row)
    assert info(b, path)["state"] == "STALE"


@pytest.mark.parametrize(
    "mode", ["repair", "malformed", "unknown", "unsupported", "incomplete", "ambiguous"]
)
def test_compact_reply_and_metering(job, runtime, db19, monkeypatch, mode):  # noqa: F811
    b, _, path, run = job
    calls = []

    def simulated(request, timeout):
        ctx = request["packet"]["context"]
        calls.append(ctx)
        refs = [key for s in ctx["sources"] for key in s["sentences"]]
        assert refs and "step_id" not in ctx
        row = {
            "element": "M01",
            "text": "需回查原件",
            "gap": "尚缺核对",
            "condition": "按原始材料核验",
            "alternative": "可能有其他解释",
            "refs": refs + refs[:1],
        }
        if mode == "unknown":
            row["refs"].append("E99")
        if mode == "unsupported":
            row["text"] = "引用《虚构法律》第九条。"
        if mode == "ambiguous":
            row["text"] = "保密正文：借款人可能已收到款项。"
        body = json.dumps({"records": [row], "uncovered": []})
        if mode == "malformed":
            body = "保密正文" + body
        return {
            "model": ROUTE["model"],
            "version": ROUTE["version"],
            "input_tokens": 1234,
            "output_tokens": 567,
            "content": None if mode == "incomplete" else body,
        }

    monkeypatch.setattr(worker.roles, "_gateway", simulated)
    assert worker.tick(runtime)
    assert len(calls) == 1 and not worker.tick(runtime)
    report = info(b, path)
    assert report["costs"]["usage"] == {"input_tokens": 1234, "output_tokens": 567}
    assert not report["can_approve"]
    if mode == "repair":
        assert report["state"] == "AWAITING_REVIEW" and len(report["parts"]) == 1
        with db19.connect() as db:
            coverage = db.scalar(
                text("SELECT coverage FROM argument_run WHERE id=:id"),
                {"id": run["id"]},
            )
        assert coverage["format_fixes"] == {"draft": ["REF_DEDUP"]}
    else:
        code = {
            "malformed": "OUTPUT_FORMAT",
            "unknown": "REF_UNKNOWN",
            "unsupported": "UNSUPPORTED_CLAIM",
            "ambiguous": "REVIEW_LANGUAGE",
            "incomplete": "INCOMPLETE",
        }[mode]
        assert report["state"] == "BLOCKED" and report["parts"] == []
        assert code in report["stop_reason"]
        if mode == "ambiguous":
            assert "待主办复核" in report["stop_reason"]
        assert "保密正文" not in json.dumps(report, ensure_ascii=False)


def test_review_link_stops_before_persist(job, runtime):
    b, _, path, _ = job
    work = execute(runtime, worker.claim)
    sent = execute(runtime, worker.dispatch, *work)
    rejected = reply(sent) | {"output": None, "diagnostic": "REVIEW_LINK", "index": 0}
    execute(runtime, worker.finish, *work, sent[0], rejected)
    report = info(b, path)
    assert report["state"] == "BLOCKED" and "待主办复核" in report["stop_reason"]
    assert not report["parts"] and not report["can_approve"]
    assert report["costs"]["usage"]["input_tokens"] == 2300
