"""V0.8 预检、主办任期及同案原件。仅隔离库和合成样本。"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text

from database.migrate import migrate
from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import add, post
from tests.test_legal_citations import LAW, save
from tests.test_org_access import grant
from tests.test_org_facts import fact_input, prepare_evidence, propose
from tests.test_reasoning import draft, fail


@pytest.fixture(scope="module")
def db19(space):
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v19_argument_review")
    return space[1]


@pytest.fixture(autouse=True)
def enable(monkeypatch, db19):
    monkeypatch.setenv("CASEAXIS_ARGUMENTS", "1")
    monkeypatch.delenv("CASEAXIS_ARGUMENT_STANDARD", raising=False)
    monkeypatch.setattr("caseaxis.argument_scope.local_route", lambda: None)


def ready(b, c, law=None, **extra):
    path = c + "/organization/reasoning"
    ref = law or save(b, c, LAW)
    board = info(b, path)
    row = post(
        b,
        path,
        draft(
            board,
            gap="借条64万元，回单57万元，差额待核",
            citation_ids=[ref["id"]],
            **extra,
        ),
        None,
    )
    post(
        b,
        path + "/" + row["id"] + "/decision",
        {
            "version": board["version"],
            "decision": "confirm",
            "reason": "仅核对材料记载",
        },
        1,
    )
    r = next(r for r in info(b, path)["rows"] if r["id"] == row["id"])
    return {
        "mode": "standard",
        "side": "respondent",
        "opponent": "合成请求方",
        "issue": r["issue"],
        "cutoff": datetime.now(UTC).isoformat(),
        "as_of": LAW["as_of"],
        "rows": [{"id": row["id"], "revision": 2}],
        "excluded": [],
        "actual_statements": [],
        "route_id": "manual",
        "amount_cap": "0.000000",
        "max_rounds": 1,
    }


def test_scope_and_replay(accounts, db19, monkeypatch):
    b, assistant = accounts["lead"], accounts["assistant"]
    c = new(b)
    member = add(b, c, "assistant", assistant)
    grant(b, c, member, "read_original")
    path = c + "/organization/arguments"
    monkeypatch.delenv("CASEAXIS_ARGUMENTS")
    assert not info(b, "/api/v1/case-options").get("case_arguments")
    assert b.client.get(path + "/options").status_code == 404
    monkeypatch.setenv("CASEAXIS_ARGUMENTS", "1")
    assert info(b, "/api/v1/case-options")["case_arguments"]
    assert assistant.client.get(path + "/options").status_code == 403
    law = save(b, c, LAW)
    req = ready(b, c, law)
    other = ready(b, c, law)
    plans = path + "/plans"
    fail(b, plans, req | {"owner_id": str(uuid4())}, 400)
    fail(b, plans, req | {"side": ""}, 422)
    fail(b, plans, req | {"rows": [dict(req["rows"][0], revision=1)]}, 412)
    fail(b, plans, req | {"rows": req["rows"] * 2, "group_reason": "重复"}, 422)
    fail(b, plans, req | {"actual_statements": [{"speaker": "虚构"}]}, 422)
    fail(b, new(b) + "/organization/arguments/plans", req, 404)
    key = uuid4()
    plan = post(b, plans, req, None, key=key, expected=201)
    assert post(b, plans, req, None, key=key, expected=201) == plan
    fail(b, plans, req | {"side": "claimant"}, 409, key=key)
    assert not plan["can_start"] and plan["can_draft"] and plan["blockers"]
    assert [s["alias"] for s in plan["sources"]] == ["M01", "L01"]
    grouped = post(
        b,
        plans,
        req | {"rows": req["rows"] + other["rows"], "group_reason": "共同交付"},
        None,
        expected=201,
    )
    assert len(grouped["sources"]) == 3
    ident = {k: plan[k] for k in ("plan_id", "digest")}
    fail(b, path + "/runs", ident | {"confirmed": True}, 409)
    content = ident | {"text": "我方主张交付仍待核对。"}
    fail(b, path + "/drafts", content | {"digest": "changed"}, 412)
    post(b, path + "/drafts", content, None, expected=201)
    view = info(b, path + "/options")
    assert view["drafts"][0]["side"] == "respondent" and not view["runs"]
    target = c + "/organization/reasoning/" + req["rows"][0]["id"]
    post(
        b,
        target + "/task",
        {"version": view["version"], "title": "核对差额", "owner_id": member},
        2,
    )
    assert not info(b, path + "/options")["drafts"][0]["stale"]
    save(b, c, LAW | {"previous_id": law["id"], "version": "新版本"})
    stale = info(b, path + "/options")["drafts"][0]
    assert stale["stale"] and not stale["text"]
    fail(b, plans, req, 412, key=key)
    fail(b, path + "/drafts", content, 412)
    with db19.connect() as db:
        logs = db.execute(
            text("""SELECT details,result_ref FROM case_audit
            WHERE action LIKE 'org_argument_%' AND case_id=:c"""),
            {"c": c.split("/")[-1]},
        ).all()
        assert logs and "借条" not in str(logs) and "合成请求方" not in str(logs)
        assert not db.scalar(
            text("SELECT 1 FROM ai_run WHERE case_id=:c"), {"c": c.split("/")[-1]}
        )


def test_handover(accounts):
    b, s = accounts["lead"], accounts["successor"]
    c = new(b)
    req = ready(b, c)
    path = c + "/organization/arguments"
    key = uuid4()
    plan = post(b, path + "/plans", req, None, key=key, expected=201)
    draft_req = {
        "plan_id": plan["plan_id"],
        "digest": plan["digest"],
        "text": "合成草稿",
    }
    post(b, path + "/drafts", draft_req, None, expected=201)
    post(
        b,
        c + "/handover",
        {"new_lead_id": data(s.session())["membership_id"], "reason": "模拟交接"},
        info(b, c)["revision"],
        "handover",
    )
    replay = b.client.post(path + "/plans", headers=headers(b, key=key), json=req)
    assert replay.status_code in (403, 404) and plan["plan_id"] not in replay.text
    assert not info(s, path + "/options")["drafts"]
    fail(s, path + "/drafts", draft_req, 404)


def test_evidence_scope(kit, db19):
    b, _, c, root, _, _ = kit
    refs = prepare_evidence(kit)
    prop = propose(b, root, refs[0], "核对原话")
    entry = fact_input([prop["use"]])
    candidate = post(
        b, root + "/propositions/" + prop["id"] + "/facts", entry, 1, expected=201
    )
    post(
        b,
        root + "/facts/" + candidate["id"] + "/decisions",
        entry | {"decision": "律师确认", "reason": "核对原文", "scope": "陈述事实"},
        1,
    )
    board = info(b, root + "/reasoning")
    fact = board["facts"][0]
    counter = next(
        s["id"] for s in board["sources"] if s["id"] not in fact["source_ids"]
    )
    req = ready(
        b,
        c,
        fact_ids=[fact["id"]],
        support_ids=fact["source_ids"],
        counter_ids=[counter],
    )
    path = root + "/arguments"
    fail(b, path + "/plans", req | {"cutoff": "2000-01-01T12:00:00+08:00"}, 422)
    plan = post(b, path + "/plans", req, None, expected=201)
    assert {s["id"] for s in plan["sources"] if s["kind"] == "evidence"} == {
        counter,
        *fact["source_ids"],
    }
    with db19.connect() as db:
        src = db.scalar(
            text("SELECT id FROM evidence_version WHERE :u=ANY(deps)"),
            {"u": fact["source_ids"][0]},
        )
    post(b, root + "/entries/" + str(src) + "/withdrawals", {"reason": "重新核对"}, 1)
    fail(
        b,
        path + "/drafts",
        {"plan_id": plan["plan_id"], "digest": plan["digest"], "text": "失效正文"},
        412,
    )
