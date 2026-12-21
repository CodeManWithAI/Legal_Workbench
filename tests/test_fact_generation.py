from caseaxis import directory, fact_generation

from tests.test_intake_flow import data, headers
from tests.test_workflow_hints_browser import seed


def test_generate_and_review(kit, monkeypatch):
    lead, assistant, _, root, _, _ = kit
    refs, _ = seed(kit)
    monkeypatch.setattr(
        directory.semantic_input, "related", lambda texts, **kw: ({}, None)
    )

    def rows():
        return data(
            lead.client.post(
                root + "/search", headers=headers(lead), json={"view": "workspace"}
            )
        )["records"]

    def write(path, body, rev=None, who=lead):
        return who.client.post(root + path, headers=headers(who, rev), json=body)

    assert write("/facts/generate", {}, who=assistant).status_code in (403, 404)
    h = headers(lead)

    def generate():
        return data(lead.client.post(root + "/facts/generate", headers=h, json={}))

    first = generate()
    assert generate() == first
    assert first["generated"] == 6 and first["model_groups"] == 0
    assert data(write("/facts/generate", {}))["generated"] == 0
    view = rows()
    props = [r for r in view if r["kind"] == "proposition"]
    facts = [r for r in view if r["kind"] == "fact"]
    assert len(facts) == 6 and all(
        not f["premise"] and f["state"] == "候选" for f in facts
    )
    assert sum("不同金额" in p["origin"]["gap"] for p in props) == 2
    assert any(p["event"] == "下周" and "承诺" in p["question"] for p in props)
    assert any("转述" in f["statement"] for f in facts)
    assert any(f["amount"] == "500000" for f in facts)
    f = next(f for f in facts if "承诺" in f["statement"])
    body = {
        "uses": f["uses"],
        "decision": "律师确认",
        "reason": "逐处核对",
        "scope": "仅说明承诺",
        "statement": "律师修改后的付款承诺",
    }
    path = "/facts/" + f["id"] + "/decisions"
    assert write(path, body, 1).status_code == 409
    confirmed = data(write(path, {**body, "verify_uses": True}, 1))
    assert write(path, {**body, "verify_uses": True}, 1).status_code == 412
    other = next(f for f in facts if "转述" in f["statement"])
    rejected = data(
        write(
            "/facts/" + other["id"] + "/decisions",
            {
                **body,
                "uses": other["uses"],
                "statement": other["statement"],
                "decision": "已驳回",
            },
            1,
        )
    )
    manual = {
        "question": "双方是否对账？",
        "ref": refs[0],
        "statement": "手工录入对账线索",
    }
    assert write("/facts/manual", manual, who=assistant).status_code in (403, 404)
    added = data(write("/facts/manual", manual), 201)
    assert data(write("/facts/generate", {}))["generated"] == 0
    view = {r["id"]: r for r in rows()}
    assert (
        view[confirmed["id"]]["premise"]
        and view[confirmed["id"]]["statement"] == body["statement"]
    )
    assert (
        view[rejected["id"]]["state"] == "已驳回"
        and not view[rejected["id"]]["premise"]
    )
    assert any(
        r.get("prop") == added["id"] and r.get("statement") == manual["statement"]
        for r in view.values()
    )


def test_intent():
    assert fact_generation.describe("如果验收合格我就付款")[0] == "附条件陈述"
    assert fact_generation.describe("并未支付")[0] == "否定陈述"


def test_generation_rechecks_input_and_rolls_back(kit, monkeypatch):
    lead, _, _, root, _, _ = kit
    seed(kit)
    original_selection = fact_generation.selection
    original_create = fact_generation.create
    reads = writes = 0

    def changed_selection(op):
        nonlocal reads
        reads += 1
        rows, covered = original_selection(op)
        return (rows if reads == 1 else rows[:-1]), covered

    def fail_second(op, group):
        nonlocal writes
        writes += 1
        if writes == 2:
            raise fact_generation.Problem(409, "STATE_CONFLICT")
        return original_create(op, group)

    def generate():
        return lead.client.post(root + "/facts/generate", headers=headers(lead), json={})

    def saved():
        records = data(
            lead.client.post(
                root + "/search", headers=headers(lead), json={"view": "workspace"}
            )
        )["records"]
        return {r["id"] for r in records if r["kind"] in ("proposition", "use", "fact")}

    before = saved()
    monkeypatch.setattr(
        fact_generation.semantic_input, "related", lambda texts, **kw: ({0: len(texts) - 1}, "test")
    )
    with monkeypatch.context() as patch:
        patch.setattr(fact_generation, "selection", changed_selection)
        assert generate().status_code == 412
    assert reads == 2 and saved() == before
    with monkeypatch.context() as patch:
        patch.setattr(fact_generation, "create", fail_second)
        assert generate().status_code == 409
    assert writes == 2 and saved() == before
    result = data(generate())
    assert result["generated"] == 6 and result["model_groups"] == 1
    assert data(generate())["generated"] == 0
