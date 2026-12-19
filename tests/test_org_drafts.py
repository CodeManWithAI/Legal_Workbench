from uuid import uuid4

from tests.test_case_team import add
from tests.test_intake_flow import data, headers, info, post
from tests.test_org_access import grant
from tests.test_org_library import make_unit, review


def structure(groups):
    return {
        "groups": [
            {"title": f"条目{n}", "category": "合同", "tags": "模拟", "units": us}
            for n, us in enumerate(groups, 1)
        ],
        "submit": True,
    }


def submit_draft(b, root, groups):
    return post(b, root + "/drafts", structure(groups), None, expected=201)


def approve(b, root, draft):
    return post(
        b,
        root + "/drafts/" + draft["id"] + "/decisions",
        {"decision": "已确认", "reason": "核对边界"},
        draft["revision"],
    )


def test_split(kit, accounts, monkeypatch):
    from caseaxis.operations import Operation

    b, a, c, root, paths, items = kit
    member = info(b, paths[0].split("/items")[0])["uploader_id"]
    grant(b, c, member, "read_original")
    grant(b, c, member, "edit_split")
    key = items[0]
    originals = info(a, root + "/items/" + key)
    units = [make_unit(a, root, key, page=p) for p in [1, 2, 3]]
    groups = [[u] for u in units]
    d = submit_draft(a, root, groups)
    url = root + "/drafts/" + d["id"] + "/decisions"
    body = {"decision": "已确认", "reason": "核对"}
    assert a.client.post(url, json=body, headers=headers(a, 1)).status_code == 403
    assert b.client.post(url, json=body, headers=headers(b, 1)).status_code == 409
    for u in units:
        review(b, root, key, u)
    l = accounts["counsel"]
    lawyer = add(b, c, "counsel", l)
    access = grant(b, c, lawyer, "read_original")
    g = grant(b, c, lawyer, "confirm_split")
    res = post(l, url, {"decision": "暂不拆分", "reason": "等补全"}, 1)
    newer = post(
        a,
        root + "/drafts/" + res["id"] + "/revisions",
        structure(groups),
        res["revision"],
    )
    post(
        b,
        c + "/grants/" + g["id"] + "/revoke",
        {"reason": "收回"},
        1,
        "revoke",
        g["id"],
    )
    newurl = root + "/drafts/" + newer["id"] + "/decisions"
    assert (
        l.client.post(
            newurl, json=body, headers=headers(l, newer["revision"])
        ).status_code
        == 403
    )
    grant(b, c, lawyer, "confirm_split")
    assert l.client.post(url, json=body, headers=headers(l, 1)).status_code == 412
    h = headers(l, newer["revision"])
    confirmed = data(l.client.post(newurl, json=body, headers=h))
    assert confirmed == data(l.client.post(newurl, json=body, headers=h))
    assert len(confirmed["entries"]) == 3
    for n, e in enumerate(confirmed["entries"], 1):
        entry = info(l, root + "/entries/" + e)["record"]
        ref = entry["parts"][0]["id"]
        assert info(l, root + "/refs/" + ref)["part"]["page"] == n
    post(l, root + "/entries/" + e + "/withdrawals", {"reason": "重排"}, 1)
    assert info(l, root + "/refs/" + ref)["history"]
    merge = approve(l, root, submit_draft(a, root, [units[::-1]]))
    assert (
        info(b, root + "/entries/" + merge["entries"][0])["record"]["units"]
        == units[::-1]
    )
    assert info(b, root + "/refs/" + ref)["part"]["page"] == 3
    assert info(b, root + "/items/" + key)["sha256"] == originals["sha256"]
    locate = root + "/refs/" + ref

    def unavailable(*args, **kwargs):
        raise OSError("审计写入中断")

    with monkeypatch.context() as m:
        m.setattr(Operation, "record", unavailable)
        failed = l.client.get(locate)
        assert failed.status_code == 503 and "part" not in failed.text
    post(
        b,
        c + "/grants/" + access["id"] + "/revoke",
        {"reason": "撤销原件查看"},
        1,
        "revoke",
        access["id"],
    )
    denied = l.client.get(locate)
    assert denied.status_code == 403 and "part" not in denied.text
    assert (
        a.client.post(
            root + "/drafts",
            json=structure([[units[0], str(uuid4())]]),
            headers=headers(a),
        ).status_code
        == 404
    )
