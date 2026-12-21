"""仅在独立测试库验证回收站，保留原件、权限、历史记录。"""

from caseaxis import ai_dispatch
from sqlalchemy import text

from tests.support import CASES
from tests.test_case_commands import data, headers, info, new
from tests.test_parsing import receive, start


def test_recycle_and_recover(accounts, runtime, monkeypatch):
    raw = "合成归档材料。".encode()
    lead, helper, root, batch, items = receive(
        accounts, runtime, monkeypatch, [("归档.txt", raw)]
    )
    case = root.removesuffix("/parsing")
    run_id = start(lead, root, batch)["runs"][0]["id"]
    old = info(lead, case)
    original = items[0] + "/original?file_version_id=" + batch["items"][0]["file_version_id"]
    assert lead.client.get(original).content == raw
    number = old["case_no"]
    search = CASES + "?q=" + number
    trash = search + "&trash=true"
    body = {"case_no": number}
    key = headers(lead, old["revision"])

    def send(who, action, h, payload=body):
        return who.client.post(case + "/" + action, json=payload, headers=h)

    assert info(helper, search)["total"] == 1
    assert send(helper, "trash", headers(helper, old["revision"])).status_code == 403
    assert send(lead, "trash", headers(lead, 0)).status_code == 412
    assert send(lead, "trash", key, {"case_no": "错误案号"}).status_code == 400
    assert info(lead, case) == old
    receipt = data(send(lead, "trash", key))
    assert receipt["trashed"] and receipt["revision"] == old["revision"] + 1
    assert data(send(lead, "trash", key)) == receipt
    assert send(lead, "trash", key, {}).status_code == 409
    for who in (lead, helper):
        assert info(who, search)["total"] == 0
        for url in (case, case + "/members", case + "/audit", root + "/options",
                    case + "/ai-runs", items[0], original):
            assert who.client.get(url).status_code == 404
    with runtime.db.connect() as db:
        run = db.execute(text("SELECT * FROM ai_run WHERE id=:id"), {"id": run_id}).one()
        assert ai_dispatch.eligible(db, run) == "REVOKED"
    for who in (helper, accounts["successor"], accounts["observer"]):
        assert info(who, trash)["total"] == 0
        assert send(who, "restore", headers(who, receipt["revision"])).status_code == 404
    archived = info(lead, trash)["items"]
    assert len(archived) == 1 and archived[0]["actions"] == ["restore"]
    assert send(lead, "restore", headers(lead, old["revision"])).status_code == 412
    restore = headers(lead, archived[0]["revision"])
    result = data(send(lead, "restore", restore))
    assert not result["trashed"] and result["revision"] == old["revision"] + 2
    assert data(send(lead, "restore", restore)) == result
    assert info(lead, trash)["total"] == 0
    assert info(lead, case) == {**old, "revision": result["revision"]}
    assert info(helper, search)["total"] == 1
    assert lead.client.get(original).content == raw
    events = info(lead, case + "/audit?limit=100")["items"]
    actions = [e["action"] for e in events if e["outcome"] == "ok"]
    assert actions.count("case_trash") == actions.count("case_restore") == 1
    assert "create" in actions


def test_trash_cursor_and_multiple_cycles(accounts):
    lead = accounts["lead"]
    for i in range(2):
        case = new(lead, f"回收站分页{i}")
        number = info(lead, case)["case_no"]
        for revision, action in enumerate(("trash", "restore", "trash"), 1):
            data(lead.client.post(
                case + "/" + action, headers=headers(lead, revision), json={"case_no": number}
            ))
    path = CASES + "?trash=true&limit=1"
    first = info(lead, path)
    assert first["total"] == 2
    cursor = first["next_cursor"]
    second = info(lead, path + "&cursor=" + cursor)
    assert second["items"][0]["id"] != first["items"][0]["id"]
    assert lead.client.get(CASES + "?cursor=" + cursor).status_code == 400
