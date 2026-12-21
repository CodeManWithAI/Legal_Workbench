"""只在临时库演练预算。无网关请求，不修改用户账户。"""

from decimal import Decimal

import pytest
from caseaxis import parse_jobs
from caseaxis import semantic_budget as budget
from caseaxis.protocol import Problem
from sqlalchemy import text

from database.migrate import migrate
from tests import test_parsing as parsing
from tests.test_intake_flow import data, group, headers, info, manifest

BODY = {"enabled": True, "case_limit": "10", "item_limit": "1"}


def test_semantic_policy(accounts, space, monkeypatch):
    monkeypatch.delenv("CASEAXIS_EVIDENCE_CLOUD", raising=False)
    b, a, c, _ = group(accounts)
    path = c + "/semantic-policy"
    with space[1].connect() as db:
        if not budget.ready(db):
            assert b.client.get(path).status_code == 503
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    current = info(b, path)
    assert (
        current["revision"] == 0 and not current["enabled"] and not current["available"]
    )
    monkeypatch.setenv("CASEAXIS_EVIDENCE_CLOUD", "hybrid-l1")
    assert info(b, path)["available"] and not info(b, path)["enabled"]
    assert a.client.get(path).status_code == 403
    assert a.client.put(path, json=BODY, headers=headers(a, 0)).status_code == 403
    h = headers(b, 0)
    first = data(b.client.put(path, json=BODY, headers=h))
    assert first["enabled"] and first["revision"] == 1
    assert data(b.client.put(path, json=BODY, headers=h)) == first
    off = dict(BODY, enabled=False)
    assert b.client.put(path, json=off, headers=h).status_code == 409
    assert b.client.put(path, json=off, headers=headers(b, 0)).status_code == 412
    assert not data(b.client.put(path, json=off, headers=headers(b, 1)))["enabled"]


def test_semantic_holds(accounts, space, runtime, monkeypatch, request):
    if not request.config.getoption("--live"):
        pytest.skip("含真实本地解析的预算验证随 verify 执行")
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    team = group(accounts)
    b, _, c, _ = team
    path = c + "/semantic-policy"
    data(b.client.put(path, json=BODY, headers=headers(b, 0)))

    def low(*args):
        body = manifest(*args)
        body["items"][0]["sensitivity"] = "L1"
        return body

    monkeypatch.setattr(parsing, "group", lambda _: team)
    monkeypatch.setattr(parsing, "manifest", low)
    _, _, root, body, _ = parsing.receive(accounts, runtime, monkeypatch)
    rid = parsing.start(b, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    with runtime.db.begin() as db:
        run = db.execute(text("SELECT * FROM ai_run WHERE id=:r"), {"r": rid}).one()
        assert run.state == "SUCCEEDED"
        with pytest.raises(Problem) as err:
            budget.reserve(db, run, "a" * 64, Decimal("0.6"))
        assert err.value.code == "QUOTA_EXCEEDED"
        for account in budget.billing.accounts(db, run):
            db.execute(
                text("UPDATE budget_account SET ceiling=10 WHERE id=:id"),
                {"id": account.id},
            )
        job = budget.reserve(db, run, "a" * 64, Decimal("0.6"))
        assert budget.reserve(db, run, "a" * 64, Decimal("0.6")) is None
        assert budget.check_job(db, run, job)
        with db.begin_nested() as tx:
            db.execute(
                text("UPDATE budget_account SET protected=10 WHERE run_id=:r"),
                {"r": rid},
            )
            with pytest.raises(Problem):
                budget.check_job(db, run, job)
            tx.rollback()
        with pytest.raises(Problem):
            budget.reserve(db, run, "b" * 64, Decimal("0.5"))
        budget.finish(db, run, job, "SETTLED", Decimal("0.3"))
        budget.finish(db, run, job, "SETTLED", Decimal("0.3"))
        other = budget.reserve(db, run, "b" * 64, Decimal("0.7"))
    data(b.client.put(path, json=dict(BODY, enabled=False), headers=headers(b, 1)))
    with runtime.db.begin() as db:
        with pytest.raises(Problem):
            budget.check_job(db, run, other)
        budget.finish(db, run, other, "PENDING")
        for row in budget.billing.accounts(db, run):
            assert row.settled == Decimal("0.3") and row.reserved == Decimal("0.7")
    view = info(b, path)
    assert Decimal(view["settled"]) == Decimal("0.3")
    assert Decimal(view["pending"]) == Decimal(view["reserved"]) == Decimal("0.7")


@pytest.mark.parametrize(
    "late", [False, True, "offline", "over_budget", "L2", "config"]
)
def test_completed_once(accounts, space, runtime, monkeypatch, request, late):
    """真实解析、上下文、三层预占与落库。网关全部替换，模拟已计费的迟到响应。"""
    from caseaxis import semantic_dispatch as dispatch

    if not request.config.getoption("--live"):
        pytest.skip("随 verify 执行")
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    team = group(accounts)
    b, _, c, _ = team
    path = c + "/semantic-policy"
    data(b.client.put(path, json=BODY, headers=headers(b, 0)))
    usage = {"input_tokens": 21, "output_tokens": 10, "cached_tokens": 0}
    sent = []

    def synthetic(command, packet, timeout, *, allow_hybrid=False):
        assert command == "workflow_semantics.py"
        result = {"model": dispatch.policy.MODEL, "prompt": dispatch.policy.PROMPT}
        if packet["mode"] == "estimate":
            return {**result, "upper": "0.5"}
        assert allow_hybrid and packet["mode"] == "analyze"
        sent.append(True)
        if late == "config":
            return {"refused": "CONFIG"}
        if late == "offline":
            raise TimeoutError()
        if late:
            data(
                b.client.put(
                    path, json=dict(BODY, enabled=False), headers=headers(b, 1)
                )
            )
        candidate = {
            "id": 1,
            "type": "已付陈述",
            "subject": "我",
            "action": "付了",
            "amount": "100元",
            "time": "",
            "amounts": ["100元"],
        }
        return {
            **result,
            "tariff": "off",
            "cost": "0.1",
            "usage": usage,
            "items": [candidate],
        }

    def low(*args):
        body = manifest(*args)
        body["items"][0]["sensitivity"] = "L2" if late == "L2" else "L1"
        return body

    monkeypatch.setattr(dispatch.semantic_input, "gateway", synthetic)
    monkeypatch.setattr(dispatch.semantic_input, "related", lambda _: ({}, None))
    monkeypatch.delenv("CASEAXIS_EVIDENCE_CLOUD", raising=False)
    monkeypatch.setattr(parsing, "group", lambda _: team)
    monkeypatch.setattr(parsing, "manifest", low)
    _, _, root, body, _ = parsing.receive(
        accounts, runtime, monkeypatch, [("收款.txt", "我付了100元。".encode())]
    )
    # 混合开关仅存在于本测试进程，供应商路径已替换。解析完成事件直接触发。
    monkeypatch.setenv("CASEAXIS_EVIDENCE_CLOUD", "hybrid-l1")
    rid = parsing.start(b, root, body)["runs"][0]["id"]
    with runtime.db.begin() as db:
        run = db.execute(text("SELECT * FROM ai_run WHERE id=:r"), {"r": rid}).one()
        firm, case, task = budget.billing.accounts(db, run)
        before = {a.id: (a.reserved, a.settled) for a in (firm, case, task)}
        assert task.ceiling == (0 if late == "L2" else 1) and case.ceiling == 0
        for account in () if late == "over_budget" else (firm, case):
            db.execute(
                text("UPDATE budget_account SET ceiling=10 WHERE id=:id"),
                {"id": account.id},
            )
    assert parse_jobs.process_one(runtime)
    if late in ("L2", "over_budget"):
        review = info(b, root + "/runs/" + rid)
        assert review["status"] == "SUCCEEDED" and not sent
        assert (
            not review["semantic_notes"]
            and Decimal(review["semantic_usage"]["case_used"]) == 0
        )
        return
    assert sent == [True]
    with runtime.db.begin() as db:
        run = db.execute(text("SELECT * FROM ai_run WHERE id=:r"), {"r": rid}).one()
        lease = db.scalar(
            text("""SELECT a.lease_id FROM work_attempt a
            JOIN work_unit w ON w.id=a.unit_id WHERE w.run_id=:r"""),
            {"r": rid},
        )
        assert lease and run.state == "SUCCEEDED"
    dispatch.completed(runtime, lease)
    dispatch.completed(runtime, lease)
    assert sent == [True]
    url = root + "/runs/" + rid
    review = info(b, url)
    assert review["actual_cost"] == "0"
    assert bool(review["semantic_notes"]) == (not late)
    summary = review["semantic_usage"]
    assert info(b, url)["semantic_usage"] == summary and sent == [True]
    expected = {"config": "0", "offline": "0.5"}.get(late, "0.1")
    assert Decimal(summary["case_used"]) == Decimal(expected)
    with runtime.db.begin() as db:
        job = db.execute(
            text("SELECT * FROM semantic_job WHERE run_id=:r"), {"r": rid}
        ).one()
        if late == "config":
            assert job.state == "RELEASED" and not job.settled
            assert not summary["measured"] and Decimal(summary["pending"]) == 0
            # 同一律所可能已有其他案件的待核费用，只退回本次预占。
            assert {
                a.id: (a.reserved, a.settled) for a in budget.billing.accounts(db, run)
            } == before
            return
        if late == "offline":
            assert job.state == "PENDING" and not job.settled
            assert (
                Decimal(summary["pending"])
                == Decimal(summary["reserved"])
                == Decimal("0.5")
            )
            assert not summary["measured"]
            return
        assert summary["measured"] == 1 and Decimal(summary["settled"]) == Decimal(
            "0.1"
        )
        assert job.state == "SETTLED" and job.settled == Decimal("0.1")
        assert job.usage == usage and job.elapsed_ms >= 0 and job.tariff == "off"
        assert job.model == dispatch.policy.MODEL
        count = db.scalar(
            text("SELECT count(*) FROM semantic_candidate WHERE job_id=:id"),
            {"id": job.id},
        )
        assert count == (0 if late else 1)
