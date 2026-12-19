import pytest
from caseaxis import worker

from tests.organization_samples import material
from tests.test_intake_flow import (
    data,
    group,
    headers,
    info,
    manifest,
    post,
    prepared,
    submit,
)
from tests.test_intake_originals import row
from tests.test_org_access import grant


def prepare_kit(accounts, space, runtime, request):
    if not request.config.getoption("--live"):
        pytest.skip("真实文件检查随 verify 运行")
    b, a, c, _ = group(accounts)
    files = [(name, raw) for name, raw, _ in list(material())[:3]]
    payload = manifest(b, files)
    path, items = prepared(a, c, payload, files)
    submit(a, path)
    for _ in files:
        assert worker.process_one(runtime)
    for p in items:
        r = row(b, p)
        assert r["state"] == "ACCEPTED", r["state"]
        post(
            b,
            p + "/source-check",
            {
                "file_version_id": r["file_version_id"],
                "reason": "模拟已核",
                "decision": "CHECKED",
            },
            r["revision"],
        )
    root = c + "/organization"
    return b, a, c, root, items, [x.rsplit("/", 1)[1] for x in items]


def search(b, root, **body):
    return data(b.client.post(root + "/search", headers=b.headers, json=body))


def test_access(kit, accounts, space):
    from tests.test_case_commands import new
    from tests.test_cases import extra

    b, a, c, root, paths, items = kit
    assert (
        a.client.post(root + "/search", headers=a.headers, json={}).status_code == 403
    )
    m = info(b, paths[0].split("/items")[0])["uploader_id"]
    g = grant(
        b, c, m, "read_original", {"kind": "item", "ids": items[:1], "levels": ["L2"]}
    )
    assert search(a, root)["total"] == 1 and search(b, root)["total"] == 3
    assert info(a, root + "/items/" + items[0])["id"] == items[0]
    assert a.client.get(root + "/items/" + items[1]).status_code == 404
    assert b.client.get(new(b) + "/organization/items/" + items[0]).status_code == 404
    with space[1].begin() as db:
        foreign = extra(db, True)
    assert (
        b.client.get(
            "/api/v1/cases/" + foreign + "/organization/items/" + items[0]
        ).status_code
        == 404
    )
    for key in ["ops", "admin", "observer", "successor", "counsel"]:
        assert accounts[key].client.get(root + "/items/" + items[0]).status_code == 404
    ch = search(b, root, limit=1)
    assert ch["next_cursor"]
    assert (
        a.client.post(
            root + "/search",
            headers=a.headers,
            json={"limit": 1, "cursor": ch["next_cursor"]},
        ).status_code
        == 422
    )
    post(
        b,
        c + "/grants/" + g["id"] + "/revoke",
        {"reason": "收回"},
        1,
        "revoke",
        g["id"],
    )
    assert a.client.get(root + "/items/" + items[0]).status_code == 403


def annotation(b, root, key, page=1):
    r = info(b, root + "/items/" + key)
    return {
        "file_version_id": r["file_version_id"],
        "page": page,
        "quote": "测试借条金额",
        "box": [0.1, 0.1, 0.8, 0.2],
        "quality": "清晰",
    }


def current(b, root, key):
    return info(b, root + "/items/" + key)["revision"]


def make_unit(b, root, key, page=1, **kwargs):
    payload = annotation(b, root, key, page) | kwargs
    return post(
        b,
        root + "/items/" + key + "/units",
        payload,
        current(b, root, key),
        expected=201,
    )["id"]


def review(b, root, key, uid, choice="纳入", **kwargs):
    return post(
        b,
        root + "/items/" + key + "/reviews",
        dict(
            file_version_id=info(b, root + "/items/" + key)["file_version_id"],
            unit_id=uid,
            decision=choice,
            reason="原文核对",
            **kwargs,
        ),
        current(b, root, key),
    )


def test_annotations_and_replay(kit, monkeypatch, space):
    from caseaxis.operations import Operation
    from sqlalchemy import text

    b, _a, _c, root, _paths, items = kit
    key = items[0]
    p = root + "/items/" + key + "/units"
    arg = annotation(b, root, key)
    h = headers(b, current(b, root, key))
    for patch in [
        {"page": 4},
        {"box": [0, 0, 0, 1]},
        {"box": [0.9, 0.5, 0.3, 0.1]},
        {"source": "FIXTURE"},
    ]:
        assert b.client.post(p, json=arg | patch, headers=h).status_code == 422
    with monkeypatch.context() as m:

        def fail(*args, **kw):
            raise OSError()

        m.setattr(Operation, "record", fail)
        assert b.client.post(p, json=arg, headers=h).status_code == 503
    assert not info(b, root + "/items/" + key)["records"]
    first = data(b.client.post(p, json=arg, headers=h), 201)
    assert first == data(b.client.post(p, json=arg, headers=h), 201)
    assert b.client.post(p, json=arg | {"page": 2}, headers=h).status_code == 409
    assert b.client.post(p, json=arg, headers=headers(b, 1)).status_code == 412
    unit = first["id"]
    assert info(b, root + "/units/" + unit)["record"]["page"] == 1
    assert search(b, root, query="测试借条", filters={"quality": "清晰"})["total"] == 1
    with space[1].connect() as db:
        events = db.execute(
            text(
                "SELECT details,result_ref FROM case_audit WHERE action='org_annotate' AND outcome='ok'"
            )
        ).all()
        assert len(events) == 1 and "测试借条" not in str(events)
    review(b, root, key, unit)
    u = make_unit(b, root, key, quality="低清")
    review(b, root, key, u, "建议", field="金额", value="50 万")
    review(b, root, key, u, "暂缓")
    changed = review(b, root, key, u, "采纳", value="金额 50 万元")["unit"]
    assert len(info(b, root + "/units/" + changed)["history"]) == 2
    review(b, root, key, changed)
    review(b, root, key, changed, "退回")
    assert info(b, root + "/units/" + u)["record"]["impact"]


def test_concurrent_and_audit(kit, space, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from caseaxis.operations import Operation

    from tests.test_case_commands import data

    b, a, c, root, paths, items = kit
    key = items[1]
    m = info(b, paths[0].split("/items")[0])["uploader_id"]
    g = grant(b, c, m, "read_original")
    grant(b, c, m, "edit_split")
    arg = annotation(a, root, key)
    arg["quote"] = "聊天流水测试"
    h = headers(a, current(a, root, key))
    p = root + "/items/" + key + "/units"

    def send(_):
        return data(a.client.post(p, json=arg, headers=h), 201)

    with ThreadPoolExecutor(2) as pool:
        assert len({r["id"] for r in pool.map(send, range(2))}) == 1
    uid = send(1)["id"]
    payload = {
        "unit_id": uid,
        "file_version_id": arg["file_version_id"],
        "decision": "纳入",
        "reason": "模拟",
    }
    assert (
        a.client.post(
            root + "/items/" + key + "/reviews",
            json=payload,
            headers=headers(a, current(a, root, key)),
        ).status_code
        == 403
    )
    post(
        b,
        c + "/grants/" + g["id"] + "/revoke",
        {"reason": "收回"},
        1,
        "revoke",
        g["id"],
    )
    assert a.client.post(p, json=arg, headers=h).status_code == 403
    assert all(
        r["actor_name"] == data(a.session())["display_name"]
        for r in info(a, c + "/audit")["items"]
    )
    assert any(r["action"] == "org_annotate" for r in info(b, c + "/audit")["items"])

    def fail(*args, **kwargs):
        raise OSError()

    with monkeypatch.context() as m:
        m.setattr(Operation, "record", fail)
        assert b.client.get(root + "/units/" + uid).status_code == 503
    assert info(b, root + "/units/" + uid)["record"]["quote"] == arg["quote"]


def test_recheck_and_block(kit):
    b, _a, _c, root, paths, items = kit
    key = items[2]
    unit = make_unit(b, root, key, quote="独立截图待补")
    review(b, root, key, unit)
    r = row(b, paths[2])
    for decision in ["PENDING", "CHECKED"]:
        post(
            b,
            paths[2] + "/source-check",
            {
                "file_version_id": r["file_version_id"],
                "decision": decision,
                "reason": "重新核对",
            },
            row(b, paths[2])["revision"],
        )
        assert info(b, root + "/units/" + unit)["record"]["impact"]
    post(
        b,
        paths[2] + "/report-misfile",
        {"reason": "模拟误传"},
        row(b, paths[2])["revision"],
    )
    assert b.client.get(root + "/units/" + unit).status_code == 404
    assert search(b, root, query="独立截图")["total"] == 0
    assert search(b, root)["total"] == 2
