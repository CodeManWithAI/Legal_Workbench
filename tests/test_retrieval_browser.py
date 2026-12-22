"""显式联验。独立库、真实 Chrome、离线解析器和 Milvus。"""

import os
from contextlib import ExitStack

import pytest
from caseaxis.retrieval_vector import Store
from caseaxis.runtime import ROOT
from playwright.sync_api import expect

from database.migrate import migrate
from tests.support import Browser
from tests.test_case_team import add
from tests.test_case_ui import account, button, click, enroll_accounts, new_case
from tests.test_org_access import grant
from tests.test_parsing_ui import preview, send


@pytest.mark.skipif(
    not os.getenv("CASEAXIS_TEST_RETRIEVAL"), reason="需启用独立 Milvus"
)
def test_review_and_return(web, runtime, space):
    browser, url, users, admin = web
    name = space[0]
    assert name.startswith("caseaxis_test_")
    migrate(name, "v13_retrieval")
    enroll_accounts(users, admin)
    filename = "合成款项.txt"
    quote = "借款已收到45万元，余款未交。"
    with ExitStack() as stack:
        store = Store(name)
        store.ensure()
        stack.callback(store.call, "collections/drop")
        p = account(stack, browser, url, users, "lead")
        new_case(p, "查款合成案")
        link = p.url.split("?")[0]
        case = "/api/v1" + link[len(url) :]
        send(p, [(filename, quote.encode())])
        click(preview(p, filename), "开始解析")
        expect(p.get_by_test_id("parsed-text")).to_have_text(quote, timeout=120000)
        p.get_by_text("待核线索", exact=True).first.click()
        expect(p.get_by_text("本层向量就绪 1 / 1 段")).to_be_visible(timeout=345000)
        p.get_by_label("检索待核线索").fill("借款交付")
        click(p, "开始检索")
        expect(button(p, "定位原件")).to_be_visible(timeout=30000)
        p.screenshot(path=str(ROOT / ".local/retrieval-review.png"))
        click(p, "定位原件")
        expect(p.get_by_role("region", name="原件详情")).to_contain_text(filename)
        click(p, "返回解析与复核")
        expect(p.get_by_label("检索待核线索")).to_have_value("借款交付")
        leader = Browser(runtime, users, "lead").sign_in()
        helper = Browser(runtime, users, "assistant").sign_in()
        stack.callback(helper.logout)
        stack.callback(leader.logout)
        member = add(leader, case, "assistant", helper)
        grant(leader, case, member, "read_original")
        a = account(stack, browser, url, users, "assistant")
        a.goto(link)
        click(a, "原始材料")
        click(a, "解析与复核")
        expect(a.get_by_text("待核线索", exact=True)).to_have_count(0)
        edit = grant(leader, case, member, "edit_split")
        a.goto(p.url)
        a.get_by_text("待核线索", exact=True).first.click()
        a.get_by_label("检索待核线索").fill("余款")
        click(a, "开始检索")
        expect(button(a, "定位原件")).to_be_visible(timeout=20000)
        expect(button(a, "采纳")).to_have_count(0)
        expect(button(a, "构建本案索引")).to_have_count(0)
        from tests.test_case_team import post

        post(
            leader,
            case + "/grants/" + edit["id"] + "/revoke",
            {"reason": "撤销审核"},
            1,
            "revoke",
            edit["id"],
        )
        expect(button(a, "定位原件")).to_have_count(0, timeout=20000)
        p.reload()
        p.get_by_label("复核依据").fill("核对合成原文")
        click(p, "采纳")
        expect(button(p, "采纳")).to_have_count(0)
        click(p, "回到原始文件与纳入决定")
        p.get_by_text("核验与纳入", exact=True).first.click()
        p.get_by_label("核验依据").first.fill("已核对该笔金额")
        click(p, "记录决定")
        expect(p.get_by_text("已纳入", exact=True).first).to_be_visible()
        for page in [p, a]:
            page.goto(link)
            click(page, "原始材料")
            page.get_by_title("本案检索", exact=True).click()
            if page == p:
                click(page, "构建本案索引")
            else:
                expect(button(page, "构建本案索引")).to_have_count(0)
            expect(page.get_by_text("本层向量就绪 1 / 1 段")).to_be_visible(
                timeout=60000
            )
            page.get_by_label("检索已纳入原文").fill("借款交付")
            click(page, "开始检索")
            expect(page.get_by_text("未编入正式条目")).to_be_visible(timeout=20000)
            expect(page.get_by_text("可能的反向线索，请核对语境")).to_be_visible()
            if page == p:
                page.get_by_text("查看排名", exact=True).click()
                page.screenshot(path=str(ROOT / ".local/retrieval-search.png"))
            click(page, "定位原件")
            expect(page.get_by_role("region", name="原件详情")).to_contain_text(
                filename
            )
            click(page, "返回本案检索")
            expect(page.get_by_label("检索已纳入原文")).to_have_value("借款交付")
