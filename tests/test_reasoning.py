"""主办的法律分析在真实隔离库运行，仅使用合成案件和人工登记的模拟法源。"""

from uuid import uuid4

import pytest
from sqlalchemy import text

from database.migrate import migrate
from tests.support import CASES
from tests.test_case_commands import body, data, headers, info, new
from tests.test_case_team import add, post
from tests.test_legal_citations import LAW, save
from tests.test_org_access import grant
from tests.test_org_facts import fact_input, prepare_evidence, propose


@pytest.fixture(scope="module")
def upgraded(space):
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v18_reasoning")
    migrate(space[0], "v18_reasoning")
    return space[1]


def draft(board, **changes):
    return (
        dict(
            board["suggestions"][0],
            version=board["version"],
            claim="请求返还借款",
            gap="",
            reason="",
            support_ids=[],
            counter_ids=[],
            fact_ids=[],
            citation_ids=[],
        )
        | changes
    )


def fail(b, path, payload, status, rev=None, key=None):
    assert (
        b.client.post(path, headers=headers(b, rev, key), json=payload).status_code
        == status
    )


def test_prior_schema():
    # 升级前检查需在自己的空库完成，避免受用例执行次序影响。
    from contextlib import contextmanager

    from tests.conftest import isolated_space

    with contextmanager(isolated_space)() as (name, admin):
        from caseaxis.reasoning import enabled

        migrate(name, "v17_fact_link")
        with admin.connect() as conn:
            assert not enabled(conn)
        migrate(name, "v18_reasoning")
        with admin.connect() as conn:
            assert enabled(conn)
            assert conn.scalar(text("SELECT count(*) FROM reasoning_element")) == 0
            assert conn.scalar(text("SELECT to_regclass('public.agent_flow')")) is None


def test_empty_and_decisions(accounts, upgraded):
    lead = accounts["lead"]
    payload = body(lead) | {"case_type": "民间借贷", "goal": "请求返还借款"}
    cid = data(lead.client.post(CASES, headers=headers(lead), json=payload), 201)["id"]
    case = CASES + "/" + cid
    path = case + "/organization/reasoning"
    assert info(lead, "/api/v1/case-options")["case_reasoning"]
    board = info(lead, path)
    assert board["claim"] == "请求返还借款" and not board["rows"]
    assert "交付" in board["suggestions"][0]["issue"]
    key = uuid4()
    p = draft(board)
    result = post(lead, path, p, None, key=key)
    assert post(lead, path, p, None, key=key) == result
    fail(lead, path, p | {"reason": "不同请求"}, 409, key=key)
    row = info(lead, path)["rows"][0]
    assert row["warnings"] and row["state"] == "DRAFT"
    target = path + "/" + result["id"]
    decision = {
        "version": board["version"],
        "decision": "confirm",
        "reason": "核对依据",
    }
    fail(lead, target + "/decision", decision, 422, 1)
    post(lead, target + "/decision", decision | {"decision": "reject"}, 1)
    row = info(lead, path)["rows"][0]
    assert row["state"] == "REJECTED" and row["reviewer"] and row["reviewed_at"]
    fail(lead, target + "/edit", p, 412, 1)
    post(lead, target + "/edit", p | {"gap": "待查"}, 2)
    row = info(lead, path)["rows"][0]
    assert row["state"] == "DRAFT" and not row["decision_reason"]
    assert row["history"][0]["decision_reason"] == "核对依据"


def test_citation_task_authority(accounts, upgraded):
    lead, assist = accounts["lead"], accounts["assistant"]
    case = new(lead)
    member = add(lead, case, "assistant", assist)
    grant(lead, case, member, "read_original")
    grant(lead, case, member, "upload")
    path = case + "/organization/reasoning"
    assert assist.client.get(path).status_code == 403
    assert not info(assist, "/api/v1/case-options").get("case_reasoning")
    old = info(lead, path)
    ref = save(lead, case, LAW)
    outsider = new(lead)
    other = save(lead, outsider, LAW)
    board = info(lead, path)
    assert [c["id"] for c in board["citations"]] == [ref["id"]]
    fail(lead, path, draft(old), 412)
    fail(lead, path, draft(board, citation_ids=[other["id"]]), 404)
    p = draft(board, citation_ids=[ref["id"]], gap="尚缺现金交付收条")
    fail(assist, path, p, 403)
    row = post(lead, path, p, None)
    target = path + "/" + row["id"]
    foreign = outsider + "/organization/reasoning"
    fail(lead, foreign + "/" + row["id"] + "/edit", draft(info(lead, foreign)), 404, 1)
    decision = {
        "version": board["version"],
        "decision": "confirm",
        "reason": "仅确认缺口",
    }
    post(lead, target + "/decision", decision, 1)
    task = {"version": board["version"], "title": "补交现金收条", "owner_id": member}
    fail(lead, target + "/task", task | {"owner_id": str(uuid4())}, 400, 2)
    key = uuid4()
    for _ in range(2):
        assert post(lead, target + "/task", task, 2, key=key)["revision"] == 3
    fail(lead, target + "/task", task, 412, 2)
    current = info(lead, path)["rows"][0]
    assert current["state"] == "CONFIRMED" and len(current["tasks"]) == 1
    assert (
        current["tasks"][0]["display_name"]
        and current["tasks"][0]["owner_id"] == member
    )
    tasks = info(assist, case + "/intake-options")["tasks"]
    assert len(tasks) == 1 and tasks[0]["related_id"] == row["id"]
    save(lead, case, LAW | {"version": "新版本", "previous_id": ref["id"]})
    after = info(lead, path)
    assert not after["citations"] and after["rows"][0]["state"] == "STALE"
    fail(lead, target + "/task", task | {"version": after["version"]}, 412, 3)
    post(lead, target + "/edit", draft(after), 3)
    with upgraded.connect() as db:
        logs = db.execute(
            text("""SELECT details,result_ref FROM case_audit
            WHERE case_id=:c AND action LIKE 'org_reasoning_%'"""),
            {"c": case.split("/")[-1]},
        ).all()
        assert logs and "现金" not in str(logs) and LAW["url"] not in str(logs)


def test_handover_blocks_old_receipts(accounts, upgraded):
    lead, successor = accounts["lead"], accounts["successor"]
    case = new(lead)
    path = case + "/organization/reasoning"
    key = uuid4()
    p = draft(info(lead, path))
    result = post(lead, path, p, None, key=key)
    post(
        lead,
        case + "/handover",
        {"new_lead_id": data(successor.session())["membership_id"], "reason": "模拟交接"},
        info(lead, case)["revision"],
        "handover",
    )
    assert lead.client.get(path).status_code in (403, 404)
    replay = lead.client.post(path, headers=headers(lead, key=key), json=p)
    assert replay.status_code in (403, 404) and result["id"] not in replay.text
    after = info(successor, path)
    assert after["rows"] == []
    fail(successor, path + "/" + result["id"] + "/edit", draft(after), 404, 1)


def test_facts_and_evidence(kit, upgraded):
    lead, _, case, root, _, _ = kit
    refs = prepare_evidence(kit)
    prop = propose(lead, root, refs[0], "是否有还款陈述")
    p = fact_input([prop["use"]])
    candidate = post(
        lead, root + "/propositions/" + prop["id"] + "/facts", p, 1, expected=201
    )
    path = root + "/reasoning"
    assert not info(lead, path)["facts"]
    post(
        lead,
        root + "/facts/" + candidate["id"] + "/decisions",
        p | {"decision": "律师确认", "reason": "核对原文", "scope": "陈述事实"},
        1,
    )
    ref = save(lead, case, LAW)
    board = info(lead, path)
    fact = board["facts"][0]
    assert fact["text"] == p["statement"] and len(fact["source_ids"]) == 1
    opposite = next(
        s["id"] for s in board["sources"] if s["id"] not in fact["source_ids"]
    )
    payload = draft(
        board,
        citation_ids=[ref["id"]],
        fact_ids=[fact["id"]],
        support_ids=fact["source_ids"],
        counter_ids=[opposite],
    )
    fail(lead, path, payload | {"support_ids": [opposite]}, 422)
    fail(lead, path, payload | {"fact_ids": [candidate["id"]]}, 404)
    row = post(lead, path, payload, None)
    target = path + "/" + row["id"]
    post(
        lead,
        target + "/decision",
        {"version": board["version"], "decision": "confirm", "reason": "核对原件"},
        1,
    )
    current = info(lead, path)["rows"][0]
    assert current["state"] == "CONFIRMED" and not current["warnings"]
    with upgraded.connect() as db:
        entry = db.scalar(
            text("SELECT id FROM evidence_version WHERE :u=ANY(deps)"),
            {"u": fact["source_ids"][0]},
        )
    post(
        lead,
        root + "/entries/" + str(entry) + "/withdrawals",
        {"reason": "重新核对"},
        1,
    )
    after = info(lead, path)
    assert after["rows"][0]["state"] == "STALE" and not after["facts"]
    fail(lead, target + "/edit", payload, 412, 2)
