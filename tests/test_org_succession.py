"""用真实收件核对归并的权限交集、来源退回和交接后的逐项换发。"""

from sqlalchemy import text

from tests.test_case_team import until
from tests.test_intake_flow import data, headers, info, post
from tests.test_org_access import grant
from tests.test_org_drafts import structure, submit_draft
from tests.test_org_library import make_unit, review, search


def test_scope_and_succession(kit, accounts, space):
    lead, a, c, root, paths, items = kit
    n = accounts["successor"]
    member = info(lead, paths[0].split("/items")[0])["uploader_id"]
    reading = grant(lead, c, member, "read_original")
    scope = {"kind": "item", "ids": items[:1], "levels": ["L2"]}
    editing = grant(lead, c, member, "edit_split", scope)
    units = [make_unit(lead, root, k) for k in items]
    for k, u, action in zip(items, units, ["纳入", "待补", "退回"], strict=True):
        review(lead, root, k, u, action)
    bad = a.client.post(root + "/drafts", json=structure([units]), headers=headers(a))
    assert bad.status_code in (403, 404)
    with space[1].connect() as conn:
        assert (
            conn.scalar(text("SELECT count(*) FROM review_revision WHERE kind='拆分'"))
            == 0
        )
    mixed = submit_draft(lead, root, [units])
    url = root + "/drafts/" + mixed["id"] + "/decisions"
    result = lead.client.post(
        url,
        json={"decision": "已确认", "reason": "混合核验测试"},
        headers=headers(lead, 1),
    )
    assert (
        result.status_code == 409 and search(lead, root, view="entries")["total"] == 0
    )
    review(a, root, items[0], units[0], "建议", field="案由", value="借贷线索")
    review(lead, root, items[0], units[0], "采纳", field="案由", value="待核实借贷线索")
    old = submit_draft(a, root, [units[:1]])
    page = root + "/drafts/" + old["id"]
    post(
        lead,
        c + "/handover",
        {"new_lead_id": data(n.session())["membership_id"], "reason": "测试换发"},
        info(lead, c)["revision"],
        "handover",
    )
    assert lead.client.get(page).status_code == 404
    assert a.client.get(page).status_code == 403
    assert info(n, page)["record"]["id"] == old["id"]
    assert any(r["action"] == "org_draft" for r in info(n, c + "/audit")["items"])
    for g in [reading, editing]:
        post(
            n,
            c + "/grants/" + g["id"] + "/confirm",
            {"valid_until": until(1)},
            2,
            "confirm",
            g["id"],
            expected=201,
        )
        assert search(a, root)["total"] == 3
        if g == reading:
            assert a.client.get(page).status_code == 404
    assert info(a, page)["record"]["id"] == old["id"]
    assert a.client.get(root + "/drafts/" + mixed["id"]).status_code == 404
