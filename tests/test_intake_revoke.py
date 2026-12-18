"""POC-06/07 用真实账号和 MinIO 分片验证切断和换发。"""

from sqlalchemy import text

from tests.test_case_commands import data, headers, info
from tests.test_case_team import permission, post, until
from tests.test_intake_flow import (
    FILES,
    batch,
    group,
    issue,
    manifest,
    put,
    stage,
    submit,
)


def test_revoke(accounts, space):
    b, a, c, g = group(accounts)
    mid = info(a, c + "/intake-options")["viewer"]
    post(
        b,
        c + "/grants",
        permission(mid) | {"action": "organize"},
        3,
        "grant",
        expected=201,
    )
    paths = []
    for step in ("resume", "merge", "submit"):
        path, items = batch(a, c, manifest(b, FILES[:1]))
        item = items[0]
        args = stage(a, item, FILES[0][1])
        if step == "submit":
            post(a, item + "/merge", args, 1)
        paths.append((path, item, args))
    post(b, c + "/grants/" + g + "/revoke", {"reason": "结束代传"}, 1, "revoke", g)
    for path, item, args in paths:
        assert put(a, item, args["session_id"], 1, FILES[0][1]).status_code == 403
        for url, payload in [
            (item + "/upload-sessions", {}),
            (item + "/merge", args),
            (path + "/submit", {}),
        ]:
            r = a.client.post(url, json=payload, headers=headers(a, 1))
            assert (
                r.status_code == 403 and r.json()["error"]["code"] == "UPLOAD_REVOKED"
            )
        assert info(b, path)["state"] == "isolated"
    assert info(a, c + "/intake-options")["actions"] == ["organize"]
    with space[1].connect() as db:
        args = {"c": c.split("/")[-1]}
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM upload_part WHERE case_id=:c AND state='isolated'"
                ),
                args,
            )
            == 3
        )
        for name in ["file_version", "outbox_event"]:
            assert not db.scalar(
                text(f"SELECT count(*) FROM {name} WHERE case_id=:c"), args
            )


def test_pause(accounts):
    b, a, c, g = group(accounts)
    n = accounts["successor"]
    path, items = batch(a, c, manifest(b, FILES[:1]))
    item = items[0]
    args = stage(a, item, FILES[0][1])
    post(
        b,
        c + "/handover",
        {"new_lead_id": data(n.session())["membership_id"], "reason": "模拟轮换"},
        3,
        "handover",
    )
    assert info(n, path)["state"] == "paused"
    assert (
        a.client.post(item + "/upload-sessions", headers=headers(a)).status_code == 403
    )
    post(
        n,
        c + "/grants/" + g + "/confirm",
        {"valid_until": until(7)},
        2,
        "confirm",
        g,
        expected=201,
    )
    assert put(a, item, args["session_id"], 1, FILES[0][1]).status_code == 403
    fresh = issue(a, item)
    assert fresh["received_parts"] == [1] and fresh["session_id"] != args["session_id"]
    post(a, item + "/merge", args | {"session_id": fresh["session_id"]}, 1)
    submit(a, path, info(a, path)["revision"])
    assert (
        info(n, path)["items"][0]["receipt_no"]
        and b.client.get(path).status_code == 404
    )
