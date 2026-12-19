from tests.test_intake_flow import headers, info, post
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_library import make_unit, review


def prepare_evidence(kit):
    b, _a, _c, root, _paths, items = kit
    us = []
    for i, quote in zip(
        items, ["甲说已经还款", "丙转述甲已还款", "丁听甲说已还款"], strict=True
    ):
        u = make_unit(b, root, i, quote=quote)
        review(b, root, i, u)
        us.append([u])
    approved = approve(b, root, submit_draft(b, root, us))
    entries = [
        info(b, root + "/entries/" + eid)["record"] for eid in approved["entries"]
    ]
    return [e["parts"][0]["id"] for e in entries]


def propose(b, root, ref, question):
    return post(
        b,
        root + "/propositions",
        {
            "question": question,
            "ref": ref,
            "direction": "正向",
            "purpose": "核对陈述",
            "subject": "同名甲",
            "event": "上个月",
            "recorded": "2026-10-01T10:00:00+08:00",
            "lawyer": True,
        },
        None,
        expected=201,
    )


def fact_input(uses):
    return {"statement": "甲曾陈述已还款", "uses": uses, "amount": "450000.12"}


def test_ledger(kit, evidence, space, accounts):
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import text

    b, a, c, root, _paths, _items = kit
    p = propose(b, root, evidence[0], "甲是否声称已还款")
    other = propose(b, root, evidence[0], "甲是否实际还款")
    assert other["id"] != p["id"]
    prop = root + "/propositions/" + p["id"]
    r = info(b, prop)
    assert (
        r["record"]["event"] == "上个月"
        and not r["record"]["from_at"]
        and r["record"]["recorded"]
    )
    assert r["relations"][0]["speaker"] == ""
    arg = fact_input([p["use"]])
    draft = post(b, prop + "/facts", arg, 1, expected=201)
    url = root + "/facts/" + draft["id"]
    decision = arg | {"decision": "律师确认", "reason": "核对原文", "scope": "陈述事实"}
    assert (
        a.client.post(
            url + "/decisions", json=decision, headers=headers(a, 1)
        ).status_code
        == 403
    )

    from tests.test_case_team import add
    from tests.test_org_access import grant

    counsel = accounts["counsel"]
    lawyer = add(b, c, "counsel", counsel)
    grant(b, c, lawyer, "read_original")
    grant(b, c, lawyer, "verify_fact")

    def send(user):
        payload = decision | {"reason": "主办核对" if user == b else "协办核对"}
        return user.client.post(
            url + "/decisions", json=payload, headers=headers(user, 1)
        )

    with ThreadPoolExecutor(2) as pool:
        res = list(pool.map(send, (b, counsel)))
    assert sorted(r.status_code for r in res) == [200, 412]
    current = next(x.json()["data"] for x in res if x.status_code == 200)
    confirmed = root + "/facts/" + current["id"]
    assert info(b, confirmed)["record"]["premise"]
    post(
        b,
        confirmed + "/assessments",
        {"support": "部分支持", "reason": "暂缺回单", "gap": "转账"},
        2,
    )
    new = post(
        b,
        prop + "/facts",
        arg | {"source": "FIXTURE", "amount": "500000"},
        1,
        expected=201,
    )
    assert info(b, confirmed)["record"]["premise"]
    assert not info(b, root + "/facts/" + new["id"])["record"]["premise"]
    assert (
        b.client.post(
            prop + "/facts", headers=headers(b, 1), json=fact_input([other["use"]])
        ).status_code
        == 422
    )
    past = current
    for d in ("存在争议", "待核实", "已驳回", "待核实", "律师确认"):
        past = post(
            b,
            root + "/facts/" + past["id"] + "/decisions",
            decision | {"current": past["id"], "decision": d},
            past["revision"],
        )
    assert (
        len(info(b, confirmed)["history"]) == 7
        and not info(b, confirmed)["record"]["premise"]
    )
    with space[1].connect() as db:
        assert (
            db.scalar(
                text("SELECT count(*) FROM fact_version WHERE prop_id=:p AND active"),
                {"p": p["id"]},
            )
            == 1
        )
        assert (
            db.scalar(
                text(
                    "SELECT count(DISTINCT subject_id) FROM proposition WHERE case_id=:c"
                ),
                {"c": c.split("/")[-1]},
            )
            == 2
        )
