"""边界回归。只在按模块创建的本地测试库和私有对象前缀中运行。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from caseaxis.cleanup import cleanup
from caseaxis.intake_access import LIMITS
from caseaxis.vault import Vault
from sqlalchemy import text

from tests.test_case_commands import headers, info, new
from tests.test_case_team import add, permission, post, proof
from tests.test_cases import extra
from tests.test_intake_flow import (
    FILES,
    batch,
    group,
    issue,
    manifest,
    prepared,
    put,
    stage,
    submit,
)


def test_task_scope(accounts):
    b, a = accounts["lead"], accounts["assistant"]
    c = new(b)
    owner = add(b, c, "assistant", a)
    tasks = [
        post(
            b,
            c + "/intake-tasks",
            {"owner_id": owner, "title": str(j)},
            None,
            expected=201,
        )["id"]
        for j in range(2)
    ]
    post(
        b,
        c + "/grants",
        permission(owner)
        | {"scope": {"kind": "TASK", "ids": tasks[:1], "levels": ["L2"]}},
        2,
        "grant",
        expected=201,
    )
    assert [t["id"] for t in info(a, c + "/intake-tasks")["items"]] == tasks[:1]
    payload = manifest(b, FILES[:1])
    for key in (None, tasks[1]):
        assert (
            a.client.post(
                c + "/submissions", json=payload | {"task_id": key}, headers=headers(a)
            ).status_code
            == 403
        )
    payload["task_id"] = tasks[0]
    path, _ = prepared(a, c, payload, FILES[:1])
    submit(a, path)
    assert info(a, c + "/intake-tasks")["items"][0]["state"] == "review"
    assert (
        a.client.post(c + "/submissions", json=payload, headers=headers(a)).status_code
        == 409
    )


def test_identity_gate(accounts, space, runtime, monkeypatch):
    b, a, c, _ = group(accounts)
    payload = manifest(b, FILES[:1])
    route = c + "/submissions"
    with space[1].begin() as db:
        ext = extra(db, True)
    assert (
        b.client.post(
            "/api/v1/cases/" + ext + "/submissions", json=payload, headers=headers(b)
        ).status_code
        == 404
    )
    assert (
        a.client.post(
            route, json=payload, headers={"Idempotency-Key": str(uuid4())}
        ).status_code
        == 403
    )
    now = runtime.now()
    with monkeypatch.context() as clock:
        clock.setattr(runtime, "now", lambda: now + 1810)
        assert a.client.post(route, json=payload, headers=headers(a)).status_code == 401
    a.bootstrap()
    a.sign_in()
    mid = info(a, c + "/intake-options")["viewer"]

    def active(value):
        with space[1].begin() as db:
            db.execute(
                text(
                    "UPDATE firm_member SET active=:value WHERE id=(SELECT membership_id FROM case_member WHERE id=:m)"
                ),
                {"value": value, "m": mid},
            )

    try:
        active(False)
        assert a.client.post(route, json=payload, headers=headers(a)).status_code == 401
    finally:
        active(True)
        a.bootstrap()
        a.sign_in()
    assert not info(b, route)["total"]


def test_competing_requests(accounts, space):
    b, a, c, g = group(accounts)
    path, _ = prepared(a, c, manifest(b, FILES[:1]), FILES[:1])
    h = headers(b, 1)
    body = {"reason": "模拟收件授权终止"}
    h["X-Step-Up"] = proof(b, c, "revoke", body, h, g).json()["data"]["proof"]
    ready = Barrier(2, timeout=8)

    def revoke():
        ready.wait()
        return b.client.post(
            c + "/grants/" + g + "/revoke", json=body, headers=h
        ).status_code

    def send():
        ready.wait()
        return a.client.post(path + "/submit", headers=headers(a, 1)).status_code

    with ThreadPoolExecutor(2) as pool:
        one, two = pool.submit(revoke), pool.submit(send)
        assert one.result() == 200
        status = two.result()
    row = info(b, path)
    assert (status, row["state"]) in [(403, "isolated"), (202, "submitted")]
    with space[1].connect() as db:
        count = db.scalar(
            text("SELECT count(*) FROM outbox_event WHERE case_id=:c"),
            {"c": c.split("/")[-1]},
        )
    assert count == int(status == 202) == int(bool(row["items"][0]["receipt_no"]))


def test_expire_and_cleanup(accounts, space, runtime, monkeypatch):
    b, a, c, g = group(accounts)
    path, items = batch(a, c, manifest(b, FILES[:1]))
    args = stage(a, items[0], FILES[0][1])
    key = Vault(runtime).put("parts", b"synthetic orphan")[0]
    with space[1].begin() as db:
        retained = db.scalar(
            text("SELECT object_key FROM upload_part WHERE item_id=:i"),
            {"i": items[0].split("/")[-1]},
        )
    with monkeypatch.context() as mp:
        mp.setitem(LIMITS, "retention_hours", -1)
        cleanup(runtime)
        cleanup(runtime)
        assert Vault(runtime).read(retained) == FILES[0][1]
        assert not list(Vault(runtime).client.list_objects("caseaxis-lab", prefix=key))
    with space[1].begin() as db:
        db.execute(
            text(
                "UPDATE case_grant SET valid_from=now()-interval '1 day',valid_until=now()-interval '1 minute' WHERE id=:g"
            ),
            {"g": g},
        )
    assert put(a, items[0], args["session_id"], 1, FILES[0][1]).status_code == 403
    cleanup(runtime)
    assert info(b, path)["state"] == "isolated"


def test_remove_and_regrant(accounts):
    b, a, c, _ = group(accounts)
    path, items = batch(a, c, manifest(b, FILES[:1]))
    s = issue(a, items[0])
    mid = info(a, c + "/intake-options")["viewer"]
    post(b, c + "/members/" + mid + "/remove", {"reason": "移除演练"}, 3, "remove", mid)
    assert put(a, items[0], s["session_id"], 1, FILES[0][1]).status_code == 404
    assert info(b, path)["state"] == "isolated"
    again = add(b, c, "assistant", a)
    post(b, c + "/grants", permission(again), 5, "grant", expected=201)
    assert a.client.get(path).status_code == 404
