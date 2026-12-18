import time
from uuid import uuid4

from sqlalchemy import text

from tests.support import CASES, Browser, prepare, reset


def extra(db, external=False):
    if external:
        firm = db.scalar(text("INSERT INTO firm(name) VALUES ('第二所') RETURNING id"))
        uid = db.scalar(
            text(
                "INSERT INTO account(login_key,display_name) VALUES ('third','其他成员') RETURNING id"
            )
        )
        mid = db.scalar(
            text("""INSERT INTO firm_member(firm_id,account_id,role,can_lead)
            VALUES (:firm,:uid,'律师',true) RETURNING id"""),
            {"firm": firm, "uid": uid},
        )
    else:
        firm, mid = db.execute(
            text("SELECT firm_id,lead_id FROM case_file WHERE case_no='YH-2026-001'")
        ).one()
    cid = db.scalar(
        text("""INSERT INTO case_file(firm_id,case_no,title,case_type,stage,status,lead_id)
        VALUES (:f,'002',:title,'民事诉讼','一审','办理中',:m) RETURNING id"""),
        {"f": firm, "m": mid, "title": "异所案件" if external else "第二宗模拟案件"},
    )
    db.execute(
        text("""INSERT INTO case_member(firm_id,case_id,membership_id,is_lead,case_role)
        VALUES (:f,:c,:m,true,'lead')"""),
        {"f": firm, "m": mid, "c": cid},
    )
    return str(cid)


def test_filter(space, runtime, monkeypatch):
    _, admin = space
    users = prepare(runtime, admin)
    reset(admin)
    now = [int(time.time()) + 30]
    monkeypatch.setattr(runtime, "now", lambda: now[0])
    with admin.begin() as db:
        second, foreign = extra(db), extra(db, True)
    a = Browser(runtime, users)
    assert a.client.get(CASES).status_code == 401
    a.sign_in()
    b = Browser(runtime, users, "observer").sign_in()
    first = a.client.get(CASES, params={"limit": 1}).json()["data"]
    assert first["total"] == 2 and first["items"][0]["id"] == second
    cursor = first["next_cursor"]
    assert b.client.get(CASES, params={"cursor": cursor}).status_code == 400
    assert a.client.get(CASES, params={"cursor": cursor, "q": "输入"}).status_code == 400
    last = a.client.get(CASES, params={"cursor": cursor}).json()["data"]
    assert not last["next_cursor"] and len(last["items"]) == 1
    cid = last["items"][0]["id"]
    assert a.client.get(CASES + "/" + cid).json()["data"] == last["items"][0]
    res = a.client.get(CASES, params={"q": "青禾", "status": "办理中", "case_type": "民事诉讼"})
    assert res.json()["data"]["total"] == 1
    assert a.client.get(CASES, params={"q": "异所"}).json()["data"]["total"] == 0
    assert b.client.get(CASES).json()["data"]["items"] == []
    for browser, key in [(a, foreign), (b, cid), (b, str(uuid4()))]:
        res = browser.client.get(CASES + "/" + key)
        assert res.status_code == 404 and res.json()["error"] == {
            "code": "NOT_FOUND",
            "message": "案件不存在或不可见。",
            "retryable": False,
        }
    with admin.begin() as db:
        db.execute(text("UPDATE case_member SET active=false WHERE case_id=:c"), {"c": cid})
    assert a.client.get(CASES + "/" + cid).status_code == 404
    now[0] += 1750
    assert (
        a.client.get(CASES + "/" + second, headers={"X-CaseAxis-Activity": "user"}).status_code
        == 200
    )
    now[0] += 100
    assert a.client.get(CASES).json()["data"]["total"] == 1
    assert b.client.get(CASES).status_code == 401
    now[0] += 1700
    assert a.client.get(CASES).status_code == 401
