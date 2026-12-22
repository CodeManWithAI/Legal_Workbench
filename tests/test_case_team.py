from datetime import UTC, datetime, timedelta
from uuid import uuid4

from caseaxis import review
from caseaxis.main import execute
from caseaxis.operations import Operation
from fastapi import Request
from sqlalchemy import text

from tests.support import Browser
from tests.test_case_commands import data, headers, info, new


def proof(b, c, action, body, h, target=None, password=None):
    return b.client.post(
        "/api/v1/auth/step-up",
        json={
            "action": action,
            "target_id": target or c.split("/")[-1],
            "case_id": c.split("/")[-1],
            "password": password if password is not None else b.password,
            "payload": body,
        },
        headers=h,
    )


def test_password_confirmation(accounts, monkeypatch, runtime, space):
    b = accounts["lead"]
    c = new(b)
    payload = {"reason": "测试"}

    def attach(browser):
        @browser.client.app.post("/api/v1/consume")
        def test_route(request: Request, body: dict):
            def call(ctx):
                op = Operation(ctx, "handover", body)
                op.bind(c.split("/")[-1])
                review.consume(op)
                return {"ok": True}

            return execute(request, call)

    attach(b)
    h = headers(b, 1)

    def getproof():
        h["X-Step-Up"] = data(proof(b, c, "handover", payload, h))["proof"]

    def use(browser=b, body=payload):
        return browser.client.post(
            "/api/v1/consume", headers=h | browser.headers, json=body
        ).status_code

    for i in range(5):
        assert proof(b, c, "handover", payload, h, password="bad").status_code == (
            403 if i < 4 else 429
        )
    assert b.session().status_code == 200
    with space[1].connect() as db:
        assert db.scalar(text("SELECT sum(failures) FROM credential")) == 0
    assert runtime.cache.delete(runtime.prefix + "review-fail:" + data(b.session())["account_id"])
    getproof()
    assert use() == 200 and use() == 403
    getproof()
    assert use(body={"reason": "不同"}) == 403
    second = Browser(runtime, {"lead": b.password}).sign_in()
    attach(second)
    getproof()
    assert use(second) == 403
    second.logout()
    assert use(second) == 401
    h["X-Step-Up"] = data(proof(b, c, "grant", payload, h))["proof"]
    assert use() == 403
    assert proof(b, c, "handover", payload, h, target=str(uuid4())).status_code == 400
    getproof()
    runtime.cache.delete(runtime.prefix + "review:" + review.digest(h["X-Step-Up"]))
    assert use() == 403


def post(b, path, body, rev, action=None, target=None, key=None, expected=200):
    h = headers(b, rev, key)
    if action:
        c = "/".join(path.split("/")[:5])
        h["X-Step-Up"] = data(proof(b, c, action, body, h, target))["proof"]
    return data(b.client.post(path, json=body, headers=h), expected)


def add(b, c, role, other):
    payload = {"member_id": data(other.session())["membership_id"], "role": role}
    return post(b, c + "/members", payload, info(b, c)["revision"], expected=201)["id"]


def test_members(accounts):
    b = accounts["lead"]
    c = new(b)
    people = info(b, c + "/candidates?purpose=member")["items"]
    assert {x["display_name"] for x in people} == {"林书瑶", "周晴", "宋川"}
    a = accounts["assistant"]
    mid = add(b, c, "assistant", a)
    assert info(a, c)["actions"] == ["view"]
    assert info(a, c + "/members")["total"] == 2
    for who, role, status in [
        (a, "assistant", 409),
        (a, "counsel", 400),
        (accounts["ops"], "counsel", 400),
    ]:
        assert (
            b.client.post(
                c + "/members",
                json={"role": role, "member_id": data(who.session())["membership_id"]},
                headers=headers(b, 2),
            ).status_code
            == status
        )
    assert a.client.get(c + "/candidates").status_code == 403
    assert a.client.patch(c, json={"goal": "越权"}, headers=headers(a, 2)).status_code == 403
    assert a.client.post(c + "/members", json={}, headers=headers(a, 2)).status_code == 403
    assert accounts["observer"].client.get(c + "/members").status_code == 404
    assert mid != data(a.session())["membership_id"]


def until(days=30):
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def permission(mid):
    return {"grantee_id": mid, "valid_until": until(), "action": "upload", "scope": "case"}


def allow(b, c, mid):
    return post(b, c + "/grants", permission(mid), info(b, c)["revision"], "grant", expected=201)


def test_grant_cycle(accounts, monkeypatch, runtime):
    b, a, d = map(accounts.get, ["lead", "assistant", "counsel"])
    c = new(b)
    cross = new(b)
    who = add(b, c, "assistant", a)
    other = add(b, c, "counsel", d)
    x = add(b, cross, "assistant", a)
    assert not info(a, c + "/grants")["items"]
    for value in [x, data(a.session())["membership_id"]]:
        assert (
            b.client.post(c + "/grants", json=permission(value), headers=headers(b, 3)).status_code
            == 400
        )
    assert (
        b.client.post(c + "/grants", json=permission(who), headers=headers(b, 3)).status_code == 403
    )
    grant = allow(b, c, who)
    assert info(a, c + "/grants")["items"][0]["state"] == "active"
    assert info(d, c + "/grants")["total"] == 0
    assert info(a, cross + "/grants")["total"] == 0
    payload = permission(who)
    h = headers(b, 4)
    h["X-Step-Up"] = data(proof(b, c, "grant", payload, h))["proof"]
    assert b.client.post(c + "/grants", json=payload, headers=h).status_code == 409
    allow(b, c, other)
    post(b, c + "/grants/" + grant["id"] + "/revoke", {"reason": "撤回"}, 1, "revoke", grant["id"])
    assert info(a, c + "/grants")["items"][0]["state"] == "revoked"
    assert info(d, c + "/grants")["items"][0]["state"] == "active"
    assert info(a, c)["case_role"] == "assistant"
    renewed = allow(b, c, who)
    assert renewed["id"] != grant["id"]
    with monkeypatch.context() as patch:
        patch.setattr("caseaxis.team.instant", lambda ctx: datetime.now(UTC) + timedelta(days=32))
        # 同秒授予的两条记录按 UUID 排序，首条不一定是重新授予的那一条。
        states = {row["id"]: row["state"] for row in info(a, c + "/grants")["items"]}
        assert states == {grant["id"]: "revoked", renewed["id"]: "expired"}


def test_removal(accounts):
    b, a = accounts["lead"], accounts["assistant"]
    c = new(b)
    who = add(b, c, "assistant", a)
    allow(b, c, who)
    path = c + "/members/" + who + "/remove"
    body = {"reason": "人员调整"}
    assert b.client.post(path, json=body, headers=headers(b, 3)).status_code == 403
    post(b, path, body, 3, "remove", who)
    for sub in ("", "/members", "/grants"):
        assert a.client.get(c + sub).status_code == 404
    assert add(b, c, "assistant", a) != who and not info(a, c + "/grants")["items"]
    lead = info(b, c + "/members")["items"][0]
    assert (
        b.client.post(
            c + "/members/" + lead["id"] + "/remove", json=body, headers=headers(b, 5)
        ).status_code
        == 400
    )


def test_handover(accounts, space, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import urlencode

    from caseaxis.operations import Operation

    b, a, d, n = map(accounts.get, ["lead", "assistant", "counsel", "successor"])
    c = new(b)
    other = new(b)
    who = add(b, c, "assistant", a)
    peer = add(b, c, "counsel", d)
    one = allow(b, c, who)
    two = allow(b, c, peer)
    before = info(b, c)
    assert info(a, c + "/audit")["total"] == 0
    assert a.client.patch(c, json={"title": "不允许"}, headers=headers(a, 5)).status_code == 403
    assert info(a, c + "/audit?actor=other")["total"] == 1
    assert info(a, c + "/audit")["items"][0]["outcome"] == "deny"
    cursor = info(b, c + "/audit?limit=2")["next_cursor"]
    assert a.client.get(c + "/audit?" + urlencode({"cursor": cursor})).status_code == 400
    assert info(b, c + "/audit?" + urlencode({"cursor": cursor}))["items"]
    payload = {"new_lead_id": data(n.session())["membership_id"], "reason": "轮换"}

    def prepare():
        h = headers(b, before["revision"])
        h["X-Step-Up"] = data(proof(b, c, "handover", payload, h))["proof"]
        return h

    def submit(h):
        return b.client.post(c + "/handover", json=payload, headers=h)

    for key in ("assistant", "lead", "admin"):
        bad = dict(payload, new_lead_id=data(accounts[key].session())["membership_id"])
        assert b.client.post(c + "/handover", json=bad, headers=headers(b, 5)).status_code == 400
    h = prepare()
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise RuntimeError("事务测试")

        patch.setattr(Operation, "record", fail)
        assert submit(h).status_code == 503
    assert info(b, c) == before
    assert all(g["state"] == "active" for g in info(b, c + "/grants")["items"])
    attempts = [prepare(), prepare()]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, attempts))
    assert sorted(x.status_code for x in results) == [200, 404]
    result = data(next(x for x in results if x.status_code == 200))
    assert set(result["paused_grant_ids"]) == {one["id"], two["id"]}
    assert submit(attempts[0]).status_code == 404
    assert info(b, other)["case_role"] == "lead"
    for key in ("lead", "admin", "ops", "observer"):
        for sub in ("", "/audit", "/members", "/grants"):
            assert accounts[key].client.get(c + sub).status_code == 404
    assert info(n, c)["case_role"] == "lead"
    assert info(n, c + "/members")["total"] == 3
    assert {i["state"] for i in info(n, c + "/grants")["items"]} == {"paused"}
    path = c + "/grants/" + one["id"] + "/confirm"
    until_value = {"valid_until": until(5)}
    h = headers(n, 2)
    h["X-Step-Up"] = data(proof(n, c, "confirm", until_value, h, one["id"]))["proof"]

    def accept():
        return n.client.post(path, json=until_value, headers=h)

    accepted = data(accept(), 201)
    assert accepted["prior_grant_id"] == one["id"] and accepted["id"] != one["id"]
    assert data(accept(), 201) == accepted
    assert n.client.post(path, json=until_value, headers=headers(n, 3)).status_code == 409
    assert {x["state"] for x in info(a, c + "/grants")["items"]} == {"confirmed", "active"}
    assert info(d, c + "/grants")["items"][0]["state"] == "paused"
    with monkeypatch.context() as patch:
        patch.setattr("caseaxis.team.instant", lambda ctx: datetime.now(UTC) + timedelta(days=32))
        assert (
            n.client.post(
                c + "/grants/" + two["id"] + "/confirm", json=until_value, headers=headers(n, 2)
            ).status_code
            == 409
        )
    rows = info(n, c + "/audit")["items"]
    assert {"create", "handover", "confirm", "grant", "add"}.issubset({r["action"] for r in rows})
    assert sum(r["action"] == "handover" and r["outcome"] == "ok" for r in rows) == 1
    assert not any(x.password in str(rows) for x in accounts.values())
    assert h["X-Step-Up"] not in str(rows)
    with space[1].connect() as db:
        params = {"cid": c.split("/")[-1]}
        assert (
            db.scalar(
                text("SELECT count(*) FROM case_member WHERE case_id=:cid AND is_lead AND active"),
                params,
            )
            == 1
        )
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM case_grant WHERE case_id=:cid AND prior_grant_id IS NOT NULL"
                ),
                params,
            )
            == 1
        )


def test_external_and_disabled_candidates(accounts, space):
    from tests.support import CASES
    from tests.test_case_commands import body
    from tests.test_cases import extra

    b = accounts["lead"]
    c = new(b)
    admin = space[1]
    with admin.begin() as db:
        foreign = extra(db, external=True)
        external_id = str(
            db.scalar(text("SELECT lead_id FROM case_file WHERE id=:id"), {"id": foreign})
        )
    protected = CASES + "/" + foreign
    for segment in ("", "/candidates", "/members", "/grants", "/audit"):
        r = b.client.get(protected + segment)
        assert r.status_code == 404 and "data" not in r.json() and "异所案件" not in r.text
    assert (
        b.client.patch(protected, json={"goal": "拒绝此变更"}, headers=headers(b, 1)).status_code
        == 404
    )
    other_id = data(accounts["successor"].session())["membership_id"]
    with admin.begin() as db:
        db.execute(text("UPDATE firm_member SET active=false WHERE id=:mid"), {"mid": other_id})
    try:
        people = info(b, c + "/candidates?purpose=member")["items"]
        excluded = {external_id, other_id}
        assert not excluded.intersection(x["member_id"] for x in people)
        assert not info(b, c + "/candidates?purpose=lead")["items"]
        assert len(info(b, "/api/v1/case-options")["leads"]) == 1
        for key in excluded:
            invalid = [
                (CASES, body(b) | {"lead_id": key}),
                (c + "/members", {"role": "counsel", "member_id": key}),
                (c + "/handover", {"new_lead_id": key, "reason": "不得交接"}),
            ]
            for target, values in invalid:
                r = b.client.post(target, json=values, headers=headers(b, 1))
                assert r.status_code == 400 and "data" not in r.json()
        assert info(b, c)["revision"] == 1
        assert info(b, c + "/members")["total"] == 1
        with admin.connect() as db:
            assert (
                db.scalar(text("SELECT revision FROM case_file WHERE id=:id"), {"id": foreign}) == 1
            )
            assert (
                db.scalar(
                    text("SELECT count(*) FROM case_audit WHERE case_id=:id"), {"id": foreign}
                )
                == 0
            )
            assert (
                db.scalar(
                    text("SELECT count(*) FROM case_audit WHERE case_id=:id AND outcome='deny'"),
                    {"id": c.split("/")[-1]},
                )
                == 4
            )
    finally:
        with admin.begin() as db:
            db.execute(text("UPDATE firm_member SET active=true WHERE id=:mid"), {"mid": other_id})


def test_two_handovers_do_not_restore_earlier_grants(accounts):
    first, second, assistant = (accounts[k] for k in ("lead", "successor", "assistant"))
    c = new(first)
    mid = add(first, c, "assistant", assistant)
    original = allow(first, c, mid)

    def transfer(old, new_owner):
        payload = {"new_lead_id": data(new_owner.session())["membership_id"], "reason": "主办轮换"}
        post(old, c + "/handover", payload, info(old, c)["revision"], "handover")

    transfer(first, second)
    assert info(second, c + "/grants")["items"][0]["can_confirm"]
    assert not info(assistant, c + "/grants")["items"][0]["can_confirm"]
    transfer(second, first)
    prior = info(first, c + "/grants")["items"][0]
    assert prior["state"] == "paused" and not prior["can_confirm"]
    path = c + "/grants/" + original["id"]
    assert (
        first.client.post(
            path + "/confirm",
            json={"valid_until": until(1)},
            headers=headers(first, prior["revision"]),
        ).status_code
        == 409
    )
    post(
        first,
        path + "/revoke",
        {"reason": "重审早期授权"},
        prior["revision"],
        "revoke",
        original["id"],
    )
    assert allow(first, c, mid)["id"] != original["id"]


def test_simultaneous_grants(accounts):
    from concurrent.futures import ThreadPoolExecutor

    owner, assistant = accounts["lead"], accounts["assistant"]
    case = new(owner)
    member = add(owner, case, "assistant", assistant)
    payload = permission(member)
    requests = [headers(owner, 2), headers(owner, 2)]
    for h in requests:
        h["X-Step-Up"] = data(proof(owner, case, "grant", payload, h))["proof"]

    def submit(h):
        return owner.client.post(case + "/grants", json=payload, headers=h)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(submit, requests))
    assert sorted(r.status_code for r in responses) == [201, 412]
    grants = info(assistant, case + "/grants")
    assert grants["total"] == 1 and grants["items"][0]["state"] == "active"
    rows = info(owner, case + "/audit")["items"]
    events = {r["request_id"]: r["outcome"] for r in rows if r["action"] == "grant"}
    assert events == {
        r.json()["request_id"]: "ok" if r.status_code == 201 else "deny" for r in responses
    }
