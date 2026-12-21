from tests.test_intake_flow import headers, post
from tests.test_org_facts import propose


def test_conflict_scan(kit, evidence, monkeypatch):
    from caseaxis import semantic_input

    b, assistant, _, root, _, _ = kit
    p = propose(b, root, evidence[1], "甲是否付款")
    prop = root + "/propositions/" + p["id"]
    u = post(
        b, prop + "/uses",
        {"ref": evidence[2], "purpose": "说明乙", "direction": "正向", "lawyer": True},
        1,
    )
    uses = [p["use"], u["id"]]
    path = prop + "/check-conflicts"
    sent = []

    def match(texts):
        sent.append(len(texts))
        return {0: 1, 1: 0}, "bge-m3/test"

    monkeypatch.setattr(semantic_input, "related", match)
    for user, revision in [(assistant, 1), (b, 9)]:
        assert user.client.post(
            path, headers=headers(user, revision), json={"uses": uses}
        ).status_code in (403, 404, 412)
    assert not sent
    assert post(b, path, {"uses": uses}, 1)["pairs"] == [uses]
    assert sent == [2]
    monkeypatch.setattr(semantic_input, "related", lambda texts: ({}, None))
    result = post(b, path, {"uses": uses}, 1)
    assert result["model"] is None and not result["pairs"]
