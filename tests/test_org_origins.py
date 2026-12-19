from caseaxis.origins import ISSUES

from tests.test_intake_flow import headers, info, post
from tests.test_org_access import grant
from tests.test_org_facts import fact_input, propose
from tests.test_org_library import search


def test_groups(kit, evidence):
    b, a, c, root, paths, _items = kit
    member = info(b, paths[0].split("/items")[0])["uploader_id"]
    grant(b, c, member, "read_original")
    grant(b, c, member, "edit_split")
    p = propose(b, root, evidence[1], "甲是否付款")
    prop = root + "/propositions/" + p["id"]
    u = post(
        b,
        prop + "/uses",
        {"ref": evidence[2], "purpose": "说明乙", "direction": "正向", "lawyer": True},
        1,
    )
    uses = [p["use"], u["id"]]

    def suggest(dim, selected, source):
        args = {
            "uses": selected,
            "dimension": dim,
            "path": "甲告诉另一人",
            "relation": "转述",
            "reason": "核对两份说明",
            "origin_key": source,
        }
        draft = post(a, prop + "/origins", args, 1, expected=201)
        url = root + "/origins/" + draft["id"]
        decision = args | {"decision": "确认", "independent": True}
        assert (
            a.client.post(
                url + "/decisions", headers=headers(a, 1), json=decision
            ).status_code
            == 403
        )
        return url, decision

    url, payload = suggest("INFORMATION", uses, evidence[0])
    for use, source in zip(uses, evidence[1:], strict=True):
        path, body = suggest("MATERIAL", [use], source)
        post(b, path + "/decisions", body, 1)
    assert info(b, url)["counts"] == {"MATERIAL": 2, "INFORMATION": 0}
    assert (
        b.client.post(
            url + "/decisions",
            json=payload | {"dimension": "MATERIAL"},
            headers=headers(b, 1),
        ).status_code
        == 422
    )
    post(b, url + "/decisions", payload, 1)
    second, body = suggest("INFORMATION", [uses[0]], evidence[0])
    post(b, second + "/decisions", body, 1)
    assert info(b, url)["counts"] == {"MATERIAL": 2, "INFORMATION": 1}
    issue_ids = []
    for kind in ISSUES:
        arg = {
            "uses": uses,
            "issue_type": kind,
            "risk": "重大",
            "question": "同一还款？差额 5 万元",
        }
        r = post(a, prop + "/issues", arg, 1, expected=201)
        assert post(a, prop + "/issues", arg, 1, expected=201) == r
        issue_ids.append(r["id"])
    assert len(set(issue_ids)) == 8
    problem = root + "/issues/" + issue_ids[0]
    assert (
        a.client.post(
            problem + "/decisions",
            headers=headers(a, 1),
            json={"decision": "核查中", "reason": "演练"},
        ).status_code
        == 403
    )
    for i, state in enumerate(["核查中", "已有解释", "律师已处理"], 1):
        r = post(
            b,
            problem + "/decisions",
            {"decision": state, "reason": "金额须查明", "scope": "仅比对金额"},
            i,
        )
        problem = root + "/issues/" + r["id"]
    f = fact_input(uses)
    candidate = post(a, prop + "/facts", f, 1, expected=201)
    result = post(
        b,
        root + "/facts/" + candidate["id"] + "/decisions",
        f | {"decision": "律师确认", "scope": "陈述存在", "reason": "原文可核"},
        1,
    )
    fact = root + "/facts/" + result["id"]
    assert info(b, fact)["record"]["premise"]
    post(
        b,
        prop + "/uses",
        {
            "ref": evidence[0],
            "purpose": "核查相反解释",
            "direction": "反向",
            "lawyer": True,
        },
        1,
    )
    assert info(b, problem)["record"]["state"] == "重新核查"
    assert (
        not info(b, fact)["record"]["premise"]
        and info(b, fact)["record"]["state"] == "律师确认"
    )
    assert info(b, url)["counts"] == {"MATERIAL": 0, "INFORMATION": 0}
    assert len(info(b, url)["history"]) == 2
    from tests.test_intake_originals import row

    post(
        b,
        paths[1] + "/report-misfile",
        {"reason": "模拟封锁"},
        row(b, paths[1])["revision"],
    )
    for target in [url, problem, fact, root + "/refs/" + evidence[1]]:
        assert b.client.get(target).status_code == 404
    assert "丙转述" not in str(search(b, root, view="workspace"))
    assert info(b, root + "/refs/" + evidence[0])["part"]["quote"] == "甲说已经还款"
