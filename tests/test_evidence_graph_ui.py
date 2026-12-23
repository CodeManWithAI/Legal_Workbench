"""双身份、合成原件和真实服务。可用 CASEAXIS_TEST_GRAPH=1 额外检查 Neo4j。"""
import os
from contextlib import ExitStack

from playwright.sync_api import expect

from database.migrate import migrate
from tests.organization_samples import material
from tests.support import Browser
from tests.test_case_team import add, post
from tests.test_case_ui import account, button, click, enroll_accounts, new_case
from tests.test_intake_ui import article, decide
from tests.test_org_access import grant
from tests.test_org_library import make_unit, review, search
from tests.test_parsing_ui import send


def case_with_sources(stack, web, runtime):
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    page = account(stack, browser, url, users, "lead")
    page.set_default_timeout(20000)
    new_case(page, "核对借贷凭证")
    case = "/api/v1" + page.url.split("?")[0][len(url):]
    leader = Browser(runtime, users, "lead").sign_in()
    stack.callback(leader.logout)
    name, raw, marks = next(material())
    send(page, [(name, raw)])
    decide(article(page, name), "CHECKED", "合成材料来源已核对")
    root = case + "/organization"
    item = search(leader, root, view="workspace")["items"][0]["id"]
    for number, quote, box in marks:
        unit = make_unit(leader, root, item, page=number, quote=quote, box=box)
        review(leader, root, item, unit)
    return page, leader, case


def test_graph_navigation(request, monkeypatch, space, runtime):
    real_graph = os.environ.get("CASEAXIS_TEST_GRAPH") == "1"
    if real_graph:
        from scripts.graph_stack import load_env

        for key, val in load_env().items():
            monkeypatch.setenv(key, val)
    migrate(space[0], "v14_legal")
    web = request.getfixturevalue("web")
    browser, url, users, _ = web
    with ExitStack() as stack:
        page, leader, case = case_with_sources(stack, web, runtime)
        page.get_by_title("证据图谱", exact=True).click()
        expect(page.get_by_text("获准且已纳入 3 段", exact=False)).to_be_visible()
        if real_graph:
            page.get_by_role("button", name="两跳路径").click()
            expect(button(page, "定位原件")).to_have_count(2)
        else:
            expect(page.get_by_text("两跳路径未查", exact=False)).to_be_visible()
        page.get_by_label("节点类型").select_option("amount")
        page.get_by_label("筛选图谱节点").fill("450")
        expect(page.get_by_text("银行回单记载转账 450,000 元", exact=True)).to_be_visible()
        click(page, "定位原件")
        expect(page.get_by_role("region", name="原件详情")).to_contain_text("合卷.pdf")
        expect(page.get_by_text("第 2 / 3 页", exact=True)).to_be_visible()
        click(page, "返回证据图谱")
        expect(page.get_by_label("筛选图谱节点")).to_have_value("450")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assistant = Browser(runtime, users, "assistant").sign_in()
        stack.callback(assistant.logout)
        member = add(leader, case, "assistant", assistant)
        auth = grant(leader, case, member, "read_original")
        other = account(stack, browser, url, users, "assistant")
        other.goto(page.url)
        expect(button(other, "定位原件")).to_be_visible(timeout=20000)
        post(
            leader, case + "/grants/" + auth["id"] + "/revoke",
            {"reason": "撤销授权"}, 1, "revoke", auth["id"],
        )
        expect(button(other, "定位原件")).to_have_count(0, timeout=25000)
        expect(other.get_by_text("银行回单记载转账", exact=False)).to_have_count(0)
