"""在独立库撤回已引用的证据，核对历史决定和浏览器原文定位。"""

from contextlib import ExitStack

from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_case_ui import account, click
from tests.test_intake_flow import info, post
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_facts import propose
from tests.test_org_library import make_unit, review, search


def test_reopen_and_replay(kit, space, accounts):
    b, _, c, root, _paths, keys = kit
    name, db = space
    us = []
    for dno, unit in [(0, 0), (0, 1), (1, 0)]:
        key = keys[dno]
        mark = info(b, root + "/items/" + key)["samples"][unit]
        item = make_unit(b, root, key, source="FIXTURE", **mark)
        review(b, root, key, item)
        us.append(item)

    draft = submit_draft(b, root, [[u] for u in us])
    entries = approve(b, root, draft)["entries"]
    refs = [
        info(b, root + "/entries/" + e)["record"]["parts"][0]["id"] for e in entries
    ]
    p = propose(b, root, refs[1], "借条金额是否均已交付")
    prop = root + "/propositions/" + p["id"]

    def adduse(ref, way):
        return post(
            b,
            prop + "/uses",
            {"ref": ref, "direction": way, "purpose": "核对金额与性质", "lawyer": True},
            1,
        )["id"]

    uses = [p["use"], adduse(refs[0], "正向"), adduse(refs[2], "反向")]

    def confirm(propid, selected, statement, amount=""):
        data = {"statement": statement, "uses": selected, "amount": amount}
        fact = post(
            b, root + "/propositions/" + propid + "/facts", data, 1, expected=201
        )
        result = post(
            b,
            root + "/facts/" + fact["id"] + "/decisions",
            data
            | {"decision": "律师确认", "reason": "核对原件", "scope": "仅限所载内容"},
            1,
        )
        return root + "/facts/" + result["id"]

    post(
        b,
        prop + "/origins",
        {
            "dimension": "INFORMATION",
            "path": "借条原文",
            "relation": "直接来源",
            "uses": [uses[1]],
            "origin_key": refs[0],
            "reason": "核对原件",
        },
        1,
        expected=201,
    )
    fact = confirm(p["id"], uses, "回单记载转账金额", "450000")
    q = {
        "issue_type": "金额",
        "question": "借条50万元与回单45万元差额5万元，原因待核",
        "risk": "重大",
        "uses": uses,
    }
    issue = post(b, prop + "/issues", q, 1, expected=201)
    for state in ["核查中", "已有解释", "律师已处理"]:
        issue = post(
            b,
            root + "/issues/" + issue["id"] + "/decisions",
            {"decision": state, "reason": "金额按原件分别记录", "scope": "差额核对"},
            issue["revision"],
        )
    url_issue = root + "/issues/" + issue["id"]

    def history():
        return [
            (v["id"], v["state"], v.get("reason"), v.get("scope"), v["author"], v["at"])
            for v in info(b, url_issue)["history"]
        ]

    before = history()
    assert before[0][1] == "律师已处理"
    post(
        b,
        root + "/entries/" + entries[1] + "/withdrawals",
        {"reason": "验收撤销后重组"},
        1,
    )
    assert not info(b, fact)["record"]["premise"]
    assert info(b, url_issue)["record"]["state"] == "重新核查"
    assert history() == before
    assert (
        search(b, root, view="issues", query="差额", filters={"state": "重新核查"})[
            "total"
        ]
        == 1
    )
    assert search(b, root, view="issues", filters={"state": "律师已处理"})["total"] == 0

    def check_audits(expected):
        with db.connect() as con:
            clicks = con.execute(
                text(
                    "SELECT object_id,details FROM case_audit WHERE action='org_locate' AND outcome='ok'"
                )
            ).all()
        assert sorted(str(r.object_id) for r in clicks) == sorted(
            refs[i] for i in expected
        )
        for ref, details in clicks:
            n = refs.index(str(ref))
            assert details["entry_version"] == entries[n] and details["revision"] == 1
            assert details["unit_version"] == us[n]
            assert (
                details["file_version"]
                == info(b, root + "/items/" + keys[0])["file_version_id"]
            )
            assert "quote" not in details and "450,000" not in str(details)

    with ExitStack() as stack:
        api, port = free_port(), free_port()
        stack.enter_context(services(name, api, port))
        wait_port(api)
        wait_port(port)
        url = f"https://127.0.0.1:{port}"
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        users = {k: x.password for k, x in accounts.items()}
        page = account(stack, browser, url, users, "lead")
        page.goto(url + c.removeprefix("/api/v1") + "?tab=证据材料库")
        click(page, "展开全部原文")

        def open_entry():
            page.get_by_role("button").filter(
                has_text="1 · 合卷.pdf · 第 1 页"
            ).first.click()

        page.route(
            "**/organization/refs/*",
            lambda route: route.fulfill(
                status=503, json={"error": {"message": "引用审计未完成"}}
            ),
            times=1,
        )
        open_entry()
        expect(page.get_by_text("引用审计未完成", exact=False)).to_be_visible()
        expect(page.locator("canvas")).to_have_count(0)
        check_audits([])
        click(page, "重新载入")
        open_entry()
        expect(page.locator("canvas")).to_be_visible(timeout=20000)
        check_audits([0])
        click(page, "返回证据条目")
        click(page, "来源分组")
        click(page, "回看最初来源 ↗")
        expect(page.locator("canvas")).to_be_visible(timeout=20000)
        check_audits([0, 0])
        click(page, "返回来源分组")
        click(page, "事实账本")
        page.get_by_role("button").filter(has_text="借条金额是否均已交付").click()
        expect(page.get_by_text("需复核", exact=True).first).to_be_visible()
        entry = page.get_by_role("article").filter(has_text="回单记载转账金额").first
        entry.get_by_role("button").filter(has_text="450,000").first.click()
        expect(page.locator("canvas")).to_be_visible(timeout=20000)
        expect(page.get_by_text("第 2 / 3 页", exact=True)).to_be_visible()
        expect(page.get_by_test_id("region")).to_have_css("opacity", "1")
        check_audits([0, 0, 1])
        click(page, "返回事实账本")
        click(page, "冲突核查")
        page.get_by_role("button", name="借条金额是否均已交付", exact=True).click()
        issue_card = page.get_by_role("article").filter(
            has_text="借条50万元与回单45万元差额5万元"
        )
        expect(issue_card.locator("[role=status]")).to_have_text("重新核查")
        issue_card.get_by_text("处理历史", exact=True).click()
        history_text = issue_card.locator("details[open]").inner_text()

        assert "律师已处理" in history_text and "重新核查" not in history_text
        issue_card.get_by_role("button").filter(has_text="450,000").first.click()
        expect(page.get_by_text("第 2 / 3 页", exact=True)).to_be_visible()
        check_audits([0, 0, 1, 1])
        click(page, "返回冲突核查")
        issue_card.get_by_text("律师核查处理", exact=True).click()
        issue_card.get_by_placeholder("解释、处理意见与依据").fill(
            "依据撤回，另核实两份原件"
        )
        issue_card.get_by_role("button", name="记录处理").click()
        expect(issue_card.locator("[role=status]")).to_have_text("核查中")
        issue_card.get_by_text("处理历史", exact=True).click()
        expect(issue_card.locator("details[open]")).to_contain_text("律师已处理")
        assert history()[1:] == before and history()[0][1] == "核查中"
        click(page, "退出登录")
        expect(page.get_by_role("heading", name="登录案轴")).to_be_visible()
