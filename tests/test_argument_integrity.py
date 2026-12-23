"""按内容复查、发送边界、审计原子性和零费账本。"""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from caseaxis import argument_scope as scope
from caseaxis import argument_worker as worker
from caseaxis.operations import Operation
from caseaxis.protocol import Problem
from sqlalchemy import text

from tests.test_argument_amounts import ROUTE
from tests.test_argument_worker import execute, job, reply  # noqa: F401
from tests.test_arguments import db19, enable, ready  # noqa: F401
from tests.test_case_commands import info, new
from tests.test_case_team import post
from tests.test_reasoning import fail


def test_recheck_version(job, runtime, db19, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CASEAXIS_ARGUMENT_LIMITED", "1")
    monkeypatch.setenv("CASEAXIS_ARGUMENT_STANDARD", "1")
    lead, case, url, old = job
    work = execute(runtime, worker.claim)
    sent = execute(runtime, worker.dispatch, *work)
    execute(runtime, worker.finish, *work, sent[0], reply(sent))
    path = case + "/organization/arguments"
    with db19.connect() as db:
        req = db.scalar(
            text("""SELECT p.payload FROM argument_plan p JOIN argument_run r
                     ON p.id=r.plan_id WHERE r.id=:r"""),
            {"r": old["id"]},
        )["request"]
    review = req | {"parent_run_id": old["id"]}
    fail(lead, path + "/plans", review, 409)
    root = case + "/organization/reasoning"
    row = info(lead, root)["rows"][0]
    target = root + "/" + row["id"]
    from caseaxis.reasoning import LINKS, TEXT

    changes = {k: row[k] for k in (*TEXT, *LINKS)}
    version = info(lead, root)["version"]
    post(
        lead,
        target + "/edit",
        changes | {"gap": "已收补充说明，仍待核对", "version": version},
        2,
    )
    post(
        lead,
        target + "/decision",
        {"version": version, "decision": "confirm", "reason": "复核范围"},
        3,
    )
    assert info(lead, url)["stale"] and not info(lead, url)["parts"]
    assert info(lead, url)["differences"] == []
    review["rows"][0]["revision"] = 4
    fail(lead, path + "/plans", review | {"parent_run_id": str(uuid4())}, 404)
    plan = post(lead, path + "/plans", review, None, expected=201)
    assert plan["changes"] == [{"before": "M01", "after": "M01", "change": "修订"}]
    assert info(lead, url)["state"] == "AWAITING_REVIEW"
    request = {"confirmed": True, "plan_id": plan["plan_id"], "digest": plan["digest"]}
    idem = str(uuid4())
    run = post(lead, path + "/runs", request, None, key=idem, expected=202)
    assert post(lead, path + "/runs", request, None, key=idem, expected=202) == run
    assert len(info(lead, path + "/runs")["items"]) == 2
    assert info(lead, url)["state"] == "STALE"
    detail = info(lead, path + "/runs/" + run["id"])
    assert not detail["stale"] and detail["parent_run_id"] == old["id"]
    assert not detail["parts"]
    assert detail["comparison"]["rows"][0]["before"]
    assert detail["comparison"]["rows"][0]["after"] is None
    with db19.connect() as db:
        assert (
            db.scalar(
                text("""SELECT count(*) FROM argument_run n
          JOIN argument_run p ON p.id=n.parent_run_id
          JOIN argument_snapshot s ON s.id=n.snapshot_id AND s.previous_id=p.snapshot_id
          JOIN argument_part x ON x.run_id=p.id
          WHERE n.id=:id"""),
                {"id": run["id"]},
            )
            == 1
        )
    post(
        lead,
        path + "/runs/" + run["id"] + "/control",
        {"action": "cancel", "reason": "结束测试"},
        1,
        expected=202,
    )


def test_plan_audit_failure(accounts, db19, monkeypatch):  # noqa: F811
    lead = accounts["lead"]
    case = new(lead)
    req = ready(lead, case)
    record = Operation.record

    def refuse(self, result=None, error=None):
        if self.action == "org_argument_plan" and not error:
            raise Problem(503)
        return record(self, result, error)

    monkeypatch.setattr(Operation, "record", refuse)
    fail(lead, case + "/organization/arguments/plans", req, 503)
    with db19.connect() as db:
        for table in ("argument_snapshot", "argument_source", "argument_plan"):
            assert (
                db.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE case_id=:c"),
                    {"c": case.split("/")[-1]},
                )
                == 0
            )


def test_racing_workers(job, runtime, db19):  # noqa: F811
    b, case, url, _ = job
    with ThreadPoolExecutor(2) as pool:
        claims = list(pool.map(lambda _: execute(runtime, worker.claim), range(2)))
    assert claims.count(None) == 1
    work = next(x for x in claims if x)
    sent = execute(runtime, worker.dispatch, *work)
    with ThreadPoolExecutor(2) as pool:
        list(
            pool.map(
                lambda _: execute(runtime, worker.finish, *work, sent[0], reply(sent)),
                range(2),
            )
        )
    report = info(b, url)
    assert (
        len(report["parts"]) == 1 and report["costs"]["usage"]["input_tokens"] == 2300
    )
    with db19.connect() as db:
        assert (
            db.scalar(
                text("""SELECT count(*) FROM usage_entry e JOIN ai_run r ON r.id=e.run_id
          WHERE r.case_id=:cid AND e.event='settle'"""),
                {"cid": case.split("/")[-1]},
            )
            == 1
        )


def test_no_inference_on_rejected_plan(accounts, monkeypatch):
    b = accounts["lead"]
    case = new(b)
    req = ready(b, case) | {"route_id": "local-verified"}
    root = case + "/organization/arguments"
    monkeypatch.setattr(scope, "local_route", lambda: ROUTE | {"input_limit": 1})
    plan = post(b, root + "/plans", req, None, expected=201)
    assert not plan["can_start"] and "输入上限" in str(plan["blockers"])
    fail(b, root + "/plans", req | {"amount_cap": "0.500000"}, 422)
    fail(b, root + "/plans", req | {"route_id": "cloud"}, 422)
    fail(b, root + "/plans", req | {"mode": "practice"}, 422)
    monkeypatch.setattr(scope, "local_route", lambda: ROUTE)
    expired = post(
        b, root + "/plans", req | {"as_of": "2026-12-23"}, None, expected=201
    )
    assert not expired["can_start"] and "有效版本" in str(expired["blockers"])
    allowed = post(b, root + "/plans", req, None, expected=201)
    assert allowed["can_start"]
    with monkeypatch.context() as old:
        old.setitem(scope.argument_roles.VERSIONS, "draft", "C18.draft.4")
        fail(
            b,
            root + "/runs",
            {
                "confirmed": True,
                "plan_id": allowed["plan_id"],
                "digest": allowed["digest"],
            },
            412,
        )
    monkeypatch.setattr(scope, "local_route", lambda: ROUTE | {"binding": "c" * 64})
    fail(
        b,
        root + "/runs",
        {"confirmed": True, "plan_id": allowed["plan_id"], "digest": allowed["digest"]},
        412,
    )
    assert not info(b, root + "/runs")["items"]
