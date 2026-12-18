from tests.test_case_commands import headers, info, new
from tests.test_case_team import add, permission, post


def test_actions(accounts):
    b, a = accounts["lead"], accounts["assistant"]
    c = new(b)
    who = add(b, c, "assistant", a)
    for action in ("READ_ORIGINAL", "ORGANIZE", "UPLOAD"):
        payload = permission(who) | {
            "action": action,
            "scope": {"kind": "CASE", "ids": [], "levels": ["L1"]},
        }
        post(b, c + "/grants", payload, info(b, c)["revision"], "grant", expected=201)
    rows = info(a, c + "/grants")["items"]
    assert {g["action"] for g in rows} == {"read_original", "organize", "upload"}
    assert all(g["levels"] == ["L1"] for g in rows)
    for scope in [
        {"kind": "CASE", "ids": [], "levels": []},
        {"kind": "TASK", "ids": [who], "levels": ["L2"]},
    ]:
        assert (
            b.client.post(
                c + "/grants", json=payload | {"scope": scope}, headers=headers(b, 5)
            ).status_code
            == 400
        )


def test_gate(accounts, space):
    from uuid import uuid4

    from caseaxis.intake_access import denied, dispatch, quota
    from caseaxis.main import execute
    from fastapi import Request
    from sqlalchemy import text

    b = accounts["lead"]
    c = new(b)

    def check(op):
        if not op.manager:
            denied()

    def probe(op):
        op.match(1)
        quota(op.body.get("size", 0) < 100)
        return {"ok": True}

    for app in [b.client.app, accounts["observer"].client.app]:

        @app.post("/api/v1/cases/{case_id}/probe")
        def route(request: Request, case_id: str, body: dict):
            return dispatch(execute, request, probe, body, check)

    path = c + "/probe"

    def send(browser=b, h=None, **body):
        return browser.client.post(
            path, headers=headers(browser, 1) if h is None else h, json=body
        ).status_code

    assert send(accounts["observer"]) == 404 and send(h={}) == 403
    assert send(size=100) == 422 and send(h=headers(b, 9)) == 412
    key = str(uuid4())
    assert send(h=headers(b, 1, key)) == send(h=headers(b, 2, key)) == 200
    assert send(h=headers(b, 1, key), size=1) == 409
    with space[1].connect() as db:
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM case_audit WHERE action='probe' AND outcome='deny'"
                )
            )
            >= 5
        )


def test_tasks(accounts):
    from tests.test_case_team import allow

    b, a = accounts["lead"], accounts["assistant"]
    c = new(b)
    who = add(b, c, "assistant", a)
    for path in ("/intake-options", "/intake-tasks"):
        assert a.client.get(c + path).status_code == 403
    opts = info(b, c + "/intake-options")
    assert len(opts["people"]) == 2
    path = c + "/intake-tasks"
    payload = {"owner_id": who, "title": "合成补证"}
    assert a.client.post(path, json=payload, headers=headers(a)).status_code == 403
    t = post(b, path, payload, None, expected=201)
    post(b, path, payload | {"owner_id": opts["viewer"]}, None, expected=201)
    allow(b, c, who)
    assert [r["id"] for r in info(a, path)["items"]] == [t["id"]]


def test_transitions(accounts, space):
    from sqlalchemy import text

    from tests.test_case_commands import data
    from tests.test_case_team import allow

    b, a, n = [accounts[k] for k in ("lead", "assistant", "successor")]
    for hand in [True, False]:
        c = new(b)
        owner = add(b, c, "assistant", a)
        grant = allow(b, c, owner)["id"]
        with space[1].begin() as db:
            bid = db.scalar(
                text("""INSERT INTO intake_submission(firm_id,case_id,uploader_id,uploader_role,
              request_key,request_digest,total_bytes,submission_no,expires_at,grant_id)
              SELECT firm_id,case_id,id,'assistant',gen_random_uuid(),'x',5,'T',now()+interval '1 hour',:g
              FROM case_member WHERE id=:o RETURNING id"""),
                {"g": grant, "o": owner},
            )
        if hand:
            post(
                b,
                c + "/handover",
                {"new_lead_id": data(n.session())["membership_id"], "reason": "演练"},
                3,
                "handover",
            )
        else:
            post(
                b,
                c + "/grants/" + grant + "/revoke",
                {"reason": "演练"},
                1,
                "revoke",
                grant,
            )
        with space[1].connect() as db:
            assert db.scalar(
                text("SELECT state FROM intake_submission WHERE id=:b"), {"b": bid}
            ) == ("paused" if hand else "isolated")
