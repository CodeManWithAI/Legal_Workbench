from uuid import uuid4

from sqlalchemy import text

from tests.support import CASES


def headers(browser, rev=None, key=None):
    out = {**browser.headers, "Idempotency-Key": str(key or uuid4())}
    if rev is not None:
        out["If-Match"] = f'"{rev}"'
    return out


def data(r, status=200):
    assert r.status_code == status, (r.status_code, r.json().get("error", {}).get("code"))
    return r.json()["data"]


def info(b, c):
    return data(b.client.get(c))


def test_operation(accounts, space, monkeypatch):
    from caseaxis.main import execute
    from caseaxis.operations import Operation, conflict, write
    from fastapi import Request

    browser = accounts["lead"]
    item = info(browser, CASES)["items"][0]
    cid = item["id"]

    def action(op):
        op.query("UPDATE case_file SET title='测试写入' WHERE id=:cid")
        if op.body.get("fail"):
            conflict()
        return {"id": str(op.cid)}

    @browser.client.app.post("/api/v1/fixture")
    def route(request: Request, body: dict):
        return execute(request, write, "fixture", body, action, cid)

    def send(h, **body):
        return browser.client.post("/api/v1/fixture", json=body, headers=h)

    h = headers(browser, 1)
    assert data(send(h)) == data(send(h))
    assert send(h, new=True).status_code == 409
    assert send(headers(browser, 1)).status_code == 412
    assert send(headers(browser, 2), fail=True).status_code == 409
    assert info(browser, CASES + "/" + cid)["revision"] == 2
    with space[1].connect() as db:
        assert db.scalar(text("SELECT count(*) FROM case_audit WHERE outcome='ok'")) == 1
        assert db.scalar(text("SELECT count(*) FROM case_audit WHERE outcome='deny'")) == 3

    def fail(*args, **kw):
        raise RuntimeError

    monkeypatch.setattr(Operation, "record", fail)
    assert send(headers(browser, 2)).status_code == 503
    assert info(browser, CASES + "/" + cid)["revision"] == 2
    with space[1].begin() as db:
        db.execute(text("UPDATE case_member SET active=false WHERE case_id=:i"), {"i": cid})
    monkeypatch.undo()
    assert send(h).status_code == 404


def body(b, title="模拟合同"):
    return {
        "title": title,
        "case_type": "合同纠纷",
        "stage": "一审",
        "lead_id": data(b.session())["membership_id"],
    }


def new(b, title="模拟合同"):
    return (
        CASES + "/" + data(b.client.post(CASES, json=body(b, title), headers=headers(b)), 201)["id"]
    )


def test_options(accounts):
    for key, b in accounts.items():
        options = info(b, "/api/v1/case-options")
        assert options["can_create"] == (key in ("lead", "successor"))
        assert len(options["leads"]) == (2 if options["can_create"] else 0)
        assert len(options["case_types"]) == 5 and len(options["stages"]) == 6
        if not options["can_create"]:
            assert b.client.post(CASES, json=body(b), headers=headers(b)).status_code == 403


def test_create(accounts):
    from concurrent.futures import ThreadPoolExecutor

    b = accounts["lead"]
    payload = body(b)

    def post(d, h=None):
        return b.client.post(CASES, json=d, headers=h or headers(b))

    for missing in payload:
        assert post({k: v for k, v in payload.items() if k != missing}).status_code == 400
    for part in [
        {"title": " "},
        {"firm_id": "x"},
        {"case_type": "民事诉讼"},
        {"lead_id": data(accounts["assistant"].session())["membership_id"]},
    ]:
        assert post(payload | part).status_code == 400
    assert post(payload, {"Idempotency-Key": str(uuid4())}).status_code == 403
    types = info(b, "/api/v1/case-options")["case_types"]
    with ThreadPoolExecutor(3) as pool:
        created = list(pool.map(lambda kind: data(post(payload | {"case_type": kind}), 201), types))
    assert len({x["case_no"] for x in created}) == 5
    key = headers(b)
    assert data(post(payload, key), 201) == data(post(payload, key), 201)
    assert post(payload | {"title": "变更"}, key).status_code == 409
    alt = accounts["successor"]
    delegated = data(post(body(alt)), 201)
    c = CASES + "/" + delegated["id"]
    assert b.client.get(c).status_code == 404 and info(alt, c)["status"] == "办理中"


def test_edit(accounts, space):
    b = accounts["lead"]
    c = new(b)
    patch = {
        "title": "变更",
        "case_type": "劳动争议",
        "stage": "仲裁",
        "goal": "核对金额",
        "represented_party": "申请方",
        "cause": "争议",
    }

    def update(body, rev):
        return b.client.patch(c, json=body, headers=headers(b, rev))

    assert data(update(patch, 1))["revision"] == 2
    assert update(patch, 1).status_code == 412
    for k in ("case_no", "lead_id", "status", "firm_id"):
        assert update({k: "no"}, 2).status_code == 400
    assert data(update({"cause": None}, 2))["revision"] == 3
    assert info(b, c)["cause"] is None
    with space[1].connect() as db:
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM case_audit WHERE case_id=:c AND action='edit' AND outcome='ok' AND details ? 'fields'"
                ),
                {"c": c.split("/")[-1]},
            )
            == 2
        )


def test_view_fields(accounts):
    lead = accounts["lead"]
    case = new(lead, "独立视图检查")
    data(
        lead.client.patch(
            case, json={"case_type": "劳动争议", "goal": "核对金额"}, headers=headers(lead, 1)
        )
    )
    one = next(
        i for i in info(lead, CASES + "?case_type=劳动争议")["items"] if case.endswith(i["id"])
    )
    assert one == info(lead, CASES + "/" + one["id"])
    assert one["case_role"] == "lead" and "manage" in one["actions"] and one["goal"] == "核对金额"
    assert not info(accounts["observer"], CASES)["total"]
