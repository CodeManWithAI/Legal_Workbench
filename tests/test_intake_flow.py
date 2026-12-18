from hashlib import sha256
from uuid import uuid4

from sqlalchemy import text

from tests.intake_samples import samples
from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import add, allow, post

FILES = list(samples())


def manifest(lead, files=None):
    return {
        "items": [
            {
                "item_key": str(uuid4()),
                "original_name": name,
                "size_bytes": len(body),
                "sha256": sha256(body).hexdigest(),
                "source_type": "当事人",
                "delivery_channel": "当面",
                "copy_kind": "副本",
                "sensitivity": "L2",
                "provider_name": "模拟甲",
                "receiver_id": data(lead.session())["membership_id"],
                "received_at": "2026-09-03T10:15:00+08:00",
            }
            for name, body in (files or FILES)
        ]
    }


def group(accounts):
    lead, a = accounts["lead"], accounts["assistant"]
    c = new(lead)
    grant = allow(lead, c, add(lead, c, "assistant", a))
    return lead, a, c, grant["id"]


def batch(b, c, payload):
    row = post(b, c + "/submissions", payload, None, expected=201)
    path = c + "/submissions/" + row["id"]
    return path, [path + "/items/" + i["item_id"] for i in row["items"]]


def test_manifest(accounts, space):
    b, a, c, _g = group(accounts)
    path = c + "/submissions"
    m = manifest(b)
    item = m["items"][0]
    item.pop("provider_name")

    def send(key=None):
        return a.client.post(path, headers=headers(a, key=key), json=m)

    assert send().status_code == 400
    item["unknown_reason"] = "待查"
    item["size_bytes"] += 100000000
    assert send().status_code == 422
    item["size_bytes"] -= 100000000
    item["sensitivity"] = "L3"
    assert send().status_code == 403
    item["sensitivity"] = "L2"
    key = uuid4()
    first = data(send(key), 201)
    assert data(send(key), 201) == first and len(first["items"]) == 3
    item["copy_kind"] = "更改"
    assert send(key).status_code == 409
    assert info(b, c + "/intake-tasks")["items"][0]["kind"] == "unknown"
    other = new(b)
    item.update(prior_item_id=first["items"][0]["item_id"], change_reason="补正")
    assert (
        b.client.post(other + "/submissions", json=m, headers=headers(b)).status_code
        == 404
    )
    with space[1].connect() as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM intake_item WHERE case_id=:c"),
                {"c": c.split("/")[-1]},
            )
            == 3
        )


def issue(b, path, key=None):
    return post(b, path + "/upload-sessions", {}, None, key=key, expected=201)


def test_issue(accounts):
    b, a, c, g = group(accounts)
    _, items = batch(a, c, manifest(b))
    key = uuid4()
    item = items[0]
    one = issue(a, item, key)
    assert issue(a, item, key) == one and not one["received_parts"]
    path = item + "/upload-sessions"
    assert b.client.post(path, headers=headers(b)).status_code == 404
    a.logout()
    a.bootstrap()
    a.sign_in()
    assert a.client.post(path, headers=headers(a, key=key)).status_code == 403
    assert issue(a, item)["session_id"] != one["session_id"]
    post(b, c + "/grants/" + g + "/revoke", {"reason": "演练"}, 1, "revoke", g)
    assert a.client.post(path, headers=headers(a)).status_code == 403


def put(b, item, sid, n, buf, hash_value=None):
    return b.client.put(
        item + "/upload-sessions/" + sid + "/parts/" + str(n),
        content=buf,
        headers=b.headers
        | {
            "Content-Type": "application/octet-stream",
            "X-Part-SHA256": hash_value or sha256(buf).hexdigest(),
        },
    )


def test_parts(accounts, space):
    b, a, c, _g = group(accounts)
    _path, items = batch(a, c, manifest(b))
    item = items[2]
    s = issue(a, item)
    sid = s["session_id"]
    buf = FILES[2][1][: s["part_size"]]
    assert put(a, item, sid, 0, buf).status_code == 400
    assert put(a, item, sid, 1, buf[:-1]).status_code == 422
    assert put(a, item, sid, 1, buf, "bad").status_code == 422
    assert data(put(a, item, sid, 1, buf)) == data(put(a, item, sid, 1, buf))
    assert put(a, item, sid, 1, bytes(len(buf))).status_code == 409
    assert issue(a, item)["received_parts"] == [1]
    with space[1].connect() as db:
        assert (
            db.scalar(
                text("""SELECT count(*) FROM case_audit WHERE object_id=:item AND
            action='save_part' AND outcome='ok'"""),
                {"item": item.split("/")[-1]},
            )
            == 1
        )
    assert put(a, item, sid, 1, buf).status_code == 403
    assert info(b, c)["revision"] == 3
    with space[1].begin() as db:
        assert (
            db.execute(
                text(
                    "UPDATE upload_part SET expires_at=now()-interval '2 seconds' WHERE item_id=:i"
                ),
                {"i": item.split("/")[-1]},
            ).rowcount
            == 1
        )
    assert issue(a, item)["received_parts"] == []


def stage(b, item, body):
    s = issue(b, item)
    size = s["part_size"]
    for n, start in enumerate(range(0, len(body), size), 1):
        if n not in s["received_parts"]:
            data(put(b, item, s["session_id"], n, body[start : start + size]))
    return {
        "session_id": s["session_id"],
        "part_count": n,
        "sha256": sha256(body).hexdigest(),
    }


def test_merge(accounts, monkeypatch):
    from caseaxis.vault import Vault

    b, a, c, g = group(accounts)
    _path, items = batch(a, c, manifest(b))
    item = items[0]
    args = {
        "session_id": issue(a, item)["session_id"],
        "part_count": 1,
        "sha256": sha256(FILES[0][1]).hexdigest(),
    }

    def send():
        return a.client.post(item + "/merge", json=args, headers=headers(a, 1))

    assert send().status_code == 409
    args = stage(a, item, FILES[0][1])
    with monkeypatch.context() as mp:
        mp.setattr(Vault, "read", lambda *a: b"bad")
        assert send().status_code == 422

        def down(*args):
            raise OSError

        mp.setattr(Vault, "read", down)
        assert send().status_code == 503
    orig = Vault.put

    def race(*args):
        post(b, c + "/grants/" + g + "/revoke", {"reason": "演练"}, 1, "revoke", g)
        return orig(*args)

    monkeypatch.setattr(Vault, "put", race)
    assert send().status_code == 403


def prepared(b, c, payload, files=None):
    path, items = batch(b, c, payload)
    for item, (_, buf) in zip(items, files or FILES, strict=True):
        arg = stage(b, item, buf)
        assert post(b, item + "/merge", arg, 1)["state"] == "MERGED"
    return path, items


def submit(b, path, rev=1):
    return post(b, path + "/submit", {}, rev, expected=202)


def test_submit(accounts, monkeypatch, space):
    from concurrent.futures import ThreadPoolExecutor

    from caseaxis.operations import Operation

    b, a, c, g = group(accounts)
    path, _items = prepared(a, c, manifest(b))
    key = uuid4()

    def send(_=None):
        return a.client.post(path + "/submit", headers=headers(a, 1, key))

    with monkeypatch.context() as mp:

        def down(*args):
            raise OSError

        mp.setattr(Operation, "record", down)
        assert send().status_code == 503
    with ThreadPoolExecutor(2) as pool:
        first, second = list(pool.map(send, range(2)))
    assert data(first, 202) == data(second, 202) == data(send(), 202)
    with space[1].connect() as db:
        for table, cond, n in [
            ("outbox_event", "kind='scan'", 3),
            ("intake_item", "receipt_no IS NOT NULL", 3),
            ("case_audit", "action='submit' AND outcome='ok'", 1),
        ]:
            assert (
                db.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE case_id=:cid AND {cond}"),
                    {"cid": c.split("/")[-1]},
                )
                == n
            )
    post(b, c + "/grants/" + g + "/revoke", {"reason": "演练"}, 1, "revoke", g)
    assert send().status_code == 403


def test_duplicate(accounts):
    b, a, c, _g = group(accounts)
    files = FILES[:1]
    first, _ = prepared(b, c, manifest(b, files), files)
    submit(b, first)
    assert a.client.get(first).status_code == 404
    second, _ = prepared(a, c, manifest(b, files), files)
    submit(a, second)
    old = info(b, first)["items"][0]
    assert info(b, second)["items"][0]["duplicate_of_id"] == old["id"]
    mine = info(a, second)["items"][0]
    assert (
        "reviews" not in mine
        and "duplicate_of_id" not in mine
        and mine["receipt_no"] != old["receipt_no"]
    )
    assert info(a, c + "/submissions")["total"] == 1
    p = manifest(b, files)
    p["items"][0].update(prior_item_id=mine["id"], change_reason="补正")
    p["prior_submission_id"] = second.split("/")[-1]
    third, _ = batch(a, c, p)
    assert info(b, third)["items"][0]["prior_item_id"] == mine["id"]
    page = info(b, c + "/submissions?limit=1")
    assert (
        page["total"] == 3
        and info(b, c + "/submissions?cursor=" + page["next_cursor"])["total"] == 3
    )


def test_audit(accounts, space, caplog):
    b, a, c, _g = group(accounts)
    p, i = prepared(a, c, manifest(b, FILES[:1]), FILES[:1])
    submit(a, p)
    wrong = a.client.get(i[0] + "/original?file_version_id=" + str(uuid4()))
    assert wrong.status_code == 403
    rid = wrong.json()["request_id"]
    events = info(b, c + "/audit?limit=100")["items"]
    assert any(e["request_id"] == rid and e["outcome"] == "deny" for e in events)
    assert all(e["actor_role"] == "assistant" for e in info(a, c + "/audit")["items"])
    with space[1].connect() as db:
        audit = str(
            db.execute(
                text("SELECT details,result_ref FROM case_audit WHERE case_id=:id"),
                {"id": c.split("/")[-1]},
            ).all()
        )
    for secret in [
        "模拟甲",
        FILES[0][0],
        "session_id",
        a.password,
        "pending/",
        "parts/",
    ]:
        assert secret not in audit + caplog.text + str(events)
