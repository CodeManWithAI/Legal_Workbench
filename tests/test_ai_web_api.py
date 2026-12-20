"""隔离验收入口、任务隔离、控制与业务审计。"""

import asyncio
import json
from uuid import UUID, uuid4

import pytest
from caseaxis import ai_routes, auth
from caseaxis.main import create_app
from caseaxis.protocol import COOKIE
from caseaxis.runtime import ROOT, Runtime
from fastapi import Request
from sqlalchemy import text

from tests.support import CASES
from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import add, post
from tests.test_cases import extra


@pytest.fixture(scope="module")
def fixtures(request):
    # conftest.accounts 在 create_app 时捕获开关，退出后不改变其他测试应用。
    with pytest.MonkeyPatch.context() as env:
        env.setenv("CASEAXIS_AI_FIXTURES", "1")
        yield request.getfixturevalue("accounts")


def sample(lead, case, name="single"):
    return data(
        lead.client.post(
            case + "/ai-runs",
            headers=headers(lead),
            json={"sample": name, "version": 1},
        ),
        202,
    )


def isolated_run(admin, case):
    with admin.begin() as db:
        return str(
            db.scalar(
                text("""INSERT INTO ai_run (
                firm_id,case_id,actor_id,member_id,sample,input_version,state,total,revision)
            SELECT m.firm_id,m.case_id,m.membership_id,m.id,'six',1,'RUNNING',6,1
            FROM case_member m WHERE m.case_id=:case AND m.active AND m.is_lead
            RETURNING id"""),
                {"case": case.split("/")[-1]},
            )
        )


def advance(
    admin, run_id, *, revision, completed, state="RUNNING", failed=0, reason=None
):
    # 流和界面验收只改变合成快照，不依赖调度器或触发任何外部服务。
    with admin.begin() as db:
        db.execute(
            text("""WITH changed AS (
             UPDATE ai_run SET revision=:revision,completed=:completed,
                failed=:failed,state=:state,reason=:reason
                WHERE id=:id RETURNING id,revision,state,reason,completed,failed)
             INSERT INTO ai_run_event(run_id,seq,state,reason,completed,failed)
                SELECT * FROM changed"""),
            {
                "id": run_id,
                "state": state,
                "completed": completed,
                "failed": failed,
                "reason": reason,
                "revision": revision,
            },
        )


def test_regular_app_has_no_trigger(monkeypatch, runtime):
    def routes(rt):
        return {(r.path, m) for r in create_app(rt).routes for m in r.methods}

    monkeypatch.delenv("CASEAXIS_AI_FIXTURES", raising=False)
    normal = routes(runtime)
    assert (ai_routes.BASE, "POST") not in normal
    monkeypatch.setenv("CASEAXIS_AI_FIXTURES", "1")
    assert routes(runtime) == normal | {(ai_routes.BASE, "POST")}
    # 只读路由清单，不打开实际业务连接。
    assert routes(Runtime()) == normal


def test_snapshot_without_technical_fields_and_handoff(fixtures, space):
    first, second = fixtures["lead"], fixtures["successor"]
    c = new(first)
    run_id = isolated_run(space[1], c)
    path = c + "/ai-runs/" + run_id
    advance(space[1], run_id, revision=8, completed=5, state="BLOCKED", reason="BUDGET")
    response = first.client.get(path)
    snap = data(response)
    assert response.headers["cache-control"] == "no-store"
    contract = json.loads((ROOT / "contracts/api/ai.json").read_text(encoding="utf8"))
    example = contract["GET /cases/{case_id}/ai-runs/{run_id}"]["data"]
    assert snap == example | {"run_id": run_id, "created_at": snap["created_at"]}
    assert info(first, c + "/ai-runs") == {"items": [snap], "total": 1}

    def transfer(old, new_owner):
        body = {
            "new_lead_id": data(new_owner.session())["membership_id"],
            "reason": "轮换",
        }
        post(old, c + "/handover", body, info(old, c)["revision"], "handover")
        assert old.client.get(path).status_code == 404
        assert old.client.get(path + "/events").status_code == 404
        assert old.client.get(c + "/ai-usage").status_code == 404
        assert info(new_owner, c + "/ai-runs") == {"items": [], "total": 0}
        assert new_owner.client.get(path).status_code == 404
        assert new_owner.client.get(c + "/ai-usage").status_code == 404

    transfer(first, second)
    transfer(second, first)


def test_no_card_before_migration(fixtures, space):
    name, admin = space
    assert name.startswith("caseaxis_test_")
    b = fixtures["lead"]
    c = new(b)
    with admin.begin() as db:
        db.execute(text("ALTER TABLE ai_run RENAME TO ai_run_hidden_for_test"))
    try:
        assert info(b, c + "/ai-runs") == {"items": [], "total": 0}
        assert info(b, c)["id"] == c.split("/")[-1]
    finally:
        with admin.begin() as db:
            db.execute(text("ALTER TABLE ai_run_hidden_for_test RENAME TO ai_run"))


def test_dependent_or_pending_task_has_no_resume(fixtures, space):
    b = fixtures["lead"]
    c = new(b)
    run_id = isolated_run(space[1], c)
    path = c + "/ai-runs/" + run_id
    for revision, reason in enumerate(("PENDING_COST", "DEPENDENCY"), 2):
        advance(
            space[1],
            run_id,
            revision=revision,
            completed=2,
            state="BLOCKED",
            reason=reason,
        )
        assert info(b, path)["actions"] == ["cancel"]


def test_cross_case_and_unauthorized_access(fixtures, space):
    b = fixtures["lead"]
    c = new(b)
    for role in ("counsel", "assistant"):
        add(b, c, role, fixtures[role])
    root = c + "/ai-runs"
    run_id = isolated_run(space[1], c)
    path = root + "/" + run_id
    for role in ("counsel", "assistant", "admin", "ops", "observer"):
        denied = fixtures[role]
        for target in (root, path, path + "/events", c + "/ai-usage"):
            result = denied.client.get(target)
            assert result.status_code == 404
            assert result.headers["cache-control"] == "no-store"
            assert run_id not in result.text and "total" not in result.text
        for action in ("resume", "cancel"):
            assert (
                denied.client.post(
                    path + "/" + action, json={}, headers=headers(denied, 1)
                ).status_code
                == 404
            )
        if role in {"assistant", "counsel"}:
            log = info(denied, c + "/audit")
            assert log["total"] == 6
            assert all(e["action"] == "ai_reject" for e in log["items"])
            assert run_id not in json.dumps(log)

    cross = new(b)
    assert b.client.get(cross + "/ai-runs/" + run_id).status_code == 404
    assert info(b, cross + "/ai-runs")["total"] == 0
    with space[1].begin() as db:
        foreign = CASES + "/" + extra(db, external=True)
    other_run = isolated_run(space[1], foreign)
    for candidate in (
        root + "/" + other_run,
        foreign + "/ai-runs",
        foreign + "/ai-usage",
    ):
        assert b.client.get(candidate).status_code == 404
    assert info(b, root)["total"] == 1
    assert info(b, path)["state"] == "RUNNING"


def test_stream_rechecks_access_and_never_touches_session(fixtures, space, monkeypatch):
    b = fixtures["lead"]
    c = new(b)
    run_id = isolated_run(space[1], c)
    item = c + "/ai-runs/" + run_id
    assert (
        b.client.get(item + "/events", headers={"Last-Event-ID": "x"}).status_code
        == 400
    )
    monkeypatch.setattr(ai_routes, "PUSH_INTERVAL", 0)

    async def receive():
        return {"type": "http.request"}

    async def check():
        sid = b.client.cookies[COOKIE]
        key = b.rt.prefix + "session:" + sid
        raw = b.rt.cache.get(key)
        request = Request(
            {
                "type": "http",
                "app": b.client.app,
                "query_string": b"",
                "headers": [
                    (b"cookie", f"{COOKIE}={sid}".encode()),
                    (b"x-caseaxis-activity", b"user"),
                ],
            },
            receive=receive,
        )
        stream = ai_routes.progress(request, c.split("/")[-1], run_id, None, uuid4())
        first = await anext(stream)
        assert "id: 1\nevent: progress" in first
        assert await anext(stream) == ": keep-alive\n\n"
        advance(space[1], run_id, revision=4, completed=4, reason="Do not disclose")
        reset = await anext(stream)
        assert "id: 4\nevent: reset" in reset and "Do not disclose" not in reset
        assert b.rt.cache.get(key) == raw
        with space[1].begin() as db:
            db.execute(
                text("UPDATE ai_run SET active=false WHERE id=:id"), {"id": run_id}
            )
        assert await anext(stream) == "event: access-ended\ndata: {}\n\n"
        with pytest.raises(StopAsyncIteration):
            await anext(stream)

    asyncio.run(check())
    assert b.client.get(item).status_code == 404
    assert info(b, c + "/ai-runs")["total"] == 0
    assert b.client.get(c + "/ai-usage").status_code == 404


def test_expired_session(fixtures, space, monkeypatch):
    from tests.support import Browser

    b = fixtures["lead"]
    c = new(b)
    run_id = isolated_run(space[1], c)
    second = Browser(b.rt, {"lead": b.password}).sign_in()
    item = c + "/ai-runs/" + run_id
    assert info(second, item)["revision"] == 1
    instant = second.rt.now() + auth.IDLE + 1
    monkeypatch.setattr(second.rt, "now", lambda: instant)
    assert second.client.get(item + "/events").status_code == 401
    assert second.client.get(item).status_code == 401


def test_fixture_receipts_costs_and_cancel(fixtures, space):
    b = fixtures["lead"]
    c = new(b)
    root = c + "/ai-runs"
    h = headers(b)
    payload = {"sample": "single", "version": 1}
    assert b.client.post(root, json=payload).status_code == 403
    assert b.client.post(root, json=payload, headers=b.headers).status_code == 400
    assert (
        b.client.post(root + "?actor_id=x", json=payload, headers=h).status_code == 400
    )
    assert b.client.get(root + "?firm_id=x").status_code == 400
    for extra_fields in (
        {"firm_id": str(uuid4())},
        {"sample": "user-input"},
        {"version": True},
        {"url": "https://example.invalid/test"},
        {"sample": ["six"]},
    ):
        assert (
            b.client.post(root, json=payload | extra_fields, headers=h).status_code
            == 400
        )
    assert info(b, root)["total"] == 0
    result = data(b.client.post(root, headers=h, json=payload), 202)
    assert result == data(b.client.post(root, headers=h, json=payload), 202)
    run_id = result["run_id"]
    assert UUID(run_id)
    path = root + "/" + run_id
    rev = info(b, path)["revision"]
    assert info(b, root)["total"] == 1
    assert (
        b.client.post(path + "/cancel", headers=headers(b), json={}).status_code == 412
    )
    assert (
        b.client.post(
            path + "/cancel", headers=headers(b, rev + 1), json={}
        ).status_code
        == 412
    )
    original = headers(b, rev)
    cancel = data(b.client.post(path + "/cancel", headers=original, json={}))
    assert cancel["state"] == "CANCELLED"
    assert data(b.client.post(path + "/cancel", headers=original, json={})) == cancel
    assert info(b, path)["actions"] == []
    assert (
        b.client.post(
            path + "/resume", headers=headers(b, cancel["revision"]), json={}
        ).status_code
        == 409
    )
    cost = info(b, c + "/ai-usage")
    assert cost["currency"] == "CNY" and float(cost["reserved"]) == 0
    assert all(entry["run_id"] == run_id for entry in cost["entries"])
    history = info(b, c + "/audit")["items"]
    actions = [e["action"] for e in history]
    assert actions.count("ai_submit") == actions.count("ai_cancel") == 1
    assert "ai_reject" in actions
    submitted = next(entry for entry in history if entry["action"] == "ai_submit")
    assert submitted["object_id"] == run_id and submitted["actor_role"] == "lead"
    assert submitted["details"]["synthetic"] is True
    assert submitted["details"]["input_version"] == 1
    assert UUID(submitted["details"]["member_id"])
    assert not {"amount", "entries", "model", "token", "sample", "prompt", "url"} & set(
        submitted["details"]
    )
    assert [e["event"] for e in cost["entries"]] == ["reserve", "release"]


def test_recovery_rechecks_budget(fixtures, space):
    b = fixtures["lead"]
    c = new(b)
    run = sample(b, c, "blocked")
    path = c + "/ai-runs/" + run["run_id"]
    blocked = info(b, path)
    assert blocked["state"] == "BLOCKED" and "resume" in blocked["actions"]
    result = b.client.post(
        path + "/resume", headers=headers(b, blocked["revision"]), json={}
    )
    assert result.status_code == 409
    assert result.json()["error"]["code"] == "QUOTA_EXCEEDED"
    assert "额度仍然不足" in result.json()["error"]["message"]
    assert info(b, path)["revision"] == blocked["revision"]
    replenish(space[1], run["run_id"])
    replay = headers(b, blocked["revision"])
    first = data(b.client.post(path + "/resume", headers=replay, json={}))
    assert first["state"] == "QUEUED"
    assert data(b.client.post(path + "/resume", headers=replay, json={})) == first
    assert "resume" not in info(b, path)["actions"]


def replenish(admin, run_id):
    with admin.begin() as db:
        db.execute(
            text(
                """UPDATE budget_account SET ceiling=10 WHERE run_id=:id AND level='task'"""
            ),
            {"id": run_id},
        )
