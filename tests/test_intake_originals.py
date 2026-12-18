import pytest
from caseaxis import worker

from tests.test_intake_flow import (
    FILES,
    data,
    group,
    headers,
    info,
    manifest,
    post,
    prepared,
    submit,
)


@pytest.fixture(scope="module")
def accepted(accounts, runtime, request):
    if not request.config.getoption("--live"):
        pytest.skip("本机真实检查随 verify 运行")
    b, a, c, g = group(accounts)
    files = FILES + [("04.jpg", b"\xff\xd8damaged"), ("05.png", FILES[1][1])]
    m = manifest(b, files)
    m["items"][1].pop("provider_name")
    m["items"][1]["unknown_reason"] = "待核模拟来源"
    path, items = prepared(a, c, m, files)
    submit(a, path)
    for _ in files:
        assert worker.process_one(runtime)
    return b, a, c, g, path, items


def test_mixed(accepted):
    b, _a, _c, _g, path, _items = accepted
    rows = info(b, path)["items"]
    results = {r["original_name"][:2]: r["state"] for r in rows}
    assert results == {
        "01": "ACCEPTED",
        "02": "ACCEPTED",
        "03": "ACCEPTED",
        "04": "FAILED",
        "05": "QUARANTINED",
    }, results
    assert sum(bool(i["file_version_id"]) for i in rows) == 3


def row(b, item):
    return next(
        i for i in info(b, item.split("/items/")[0])["items"] if item.endswith(i["id"])
    )


def test_original(accepted, monkeypatch):
    from uuid import uuid4

    from caseaxis.operations import Operation
    from caseaxis.vault import Vault

    from tests.test_case_team import permission

    b, a, c, _g, path, items = accepted
    for item, (_, buf) in zip(items[:3], FILES, strict=True):
        r = row(b, item)
        url = item + "/original?file_version_id=" + r["file_version_id"]
        result = b.client.get(url)
        assert result.content == buf and result.headers["X-File-SHA256"] == r["sha256"]
        assert a.client.get(url).status_code == 403
    assert (
        b.client.get(item + "/original?file_version_id=" + str(uuid4())).status_code
        == 404
    )
    payload = permission(info(b, path)["uploader_id"]) | {
        "action": "read_original",
        "scope": {"kind": "item", "ids": [r["id"]], "levels": ["L2"]},
    }
    grant = post(b, c + "/grants", payload, 3, "grant", expected=201)["id"]
    assert a.client.get(url).content == buf
    post(b, c + "/grants/" + grant + "/revoke", {"reason": "演练"}, 1, "revoke", grant)
    assert a.client.get(url).status_code == 403
    with monkeypatch.context() as mp:
        mp.setattr(Vault, "read", lambda *a: b"bad")
        assert b.client.get(url).status_code == 503

    def down(*args):
        raise OSError

    monkeypatch.setattr(Operation, "record", down)
    assert b.client.get(url).status_code == 503


def test_decisions(accepted, monkeypatch):
    from uuid import uuid4

    from caseaxis.operations import Operation

    b, a, _c, _g, _path, items = accepted
    for item, choice in zip(items, ["CHECKED", "RETURN", "PENDING"], strict=False):
        r = row(b, item)
        rev = r["revision"]
        payload = {
            "file_version_id": r["file_version_id"],
            "decision": choice,
            "reason": "测试核对理由",
        }
        url = item + "/source-check"
        assert (
            a.client.post(url, json=payload, headers=headers(a, rev)).status_code == 403
        )
        assert (
            b.client.post(url, json=payload, headers=headers(b, rev - 1)).status_code
            == 412
        )
        assert (
            b.client.post(
                url,
                json=payload | {"file_version_id": str(uuid4())},
                headers=headers(b, rev),
            ).status_code
            == 409
        )
        if r["unknown_reason"]:
            assert (
                b.client.post(
                    url, json=payload | {"decision": "CHECKED"}, headers=headers(b, rev)
                ).status_code
                == 400
            )
        with monkeypatch.context() as mp:

            def down(*args):
                raise OSError

            mp.setattr(Operation, "record", down)
            assert (
                b.client.post(url, json=payload, headers=headers(b, rev)).status_code
                == 503
            )
        h = headers(b, rev)
        assert data(b.client.post(url, json=payload, headers=h)) == data(
            b.client.post(url, json=payload, headers=h)
        )
        final = row(b, item)
        assert (
            len(final["reviews"]) == 1
            and final["source_check"] == choice
            and final["state"] == "ACCEPTED"
        )
        assert "reviews" not in row(a, item)
        url = item + "/organization"
        assert (
            a.client.patch(url, json={}, headers=headers(a, rev + 1)).status_code == 403
        )
        assert (
            b.client.patch(
                url,
                json={"category": "回单", "notes": "模拟"},
                headers=headers(b, rev + 1),
            ).status_code
            == 200
        )


def test_misfile(accepted, runtime):
    from caseaxis.cleanup import cleanup

    b, a, c, _g, _path, items = accepted
    item = items[0]
    r = row(b, item)
    url = item + "/original?file_version_id=" + r["file_version_id"]
    assert b.client.get(url).status_code == 200
    h = headers(a, r["revision"])
    for _ in range(2):
        assert (
            a.client.post(
                item + "/report-misfile", json={"reason": "模拟错案"}, headers=h
            ).status_code
            == 200
        )
    assert b.client.get(url).status_code == 409
    assert (
        len(
            [t for t in info(b, c + "/intake-tasks")["items"] if t["kind"] == "misfile"]
        )
        == 1
    )
    cleanup(runtime)
    other = items[1]
    assert (
        b.client.get(
            other + "/original?file_version_id=" + row(b, other)["file_version_id"]
        ).status_code
        == 200
    )
