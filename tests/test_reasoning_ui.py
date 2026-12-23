"""临时库、合成 PDF 和已核验的模拟法源，真实 Chrome 联验要件矩阵。"""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

from playwright.sync_api import expect

from database.migrate import migrate
from tests.support import Browser
from tests.test_case_commands import info
from tests.test_case_team import add
from tests.test_case_ui import account, button, click
from tests.test_evidence_graph_ui import case_with_sources
from tests.test_intake_flow import post
from tests.test_legal_citations import LAW, save
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_facts import propose


def confirmed_fact(lead, case):
    root = case + "/organization"
    sources = info(lead, root + "/reasoning")["sources"]
    groups = [[s["id"]] for s in sorted(sources, key=lambda s: s["page"])]
    approved = approve(lead, root, submit_draft(lead, root, groups))
    entry = info(lead, root + "/entries/" + approved["entries"][0])["record"]
    prop = propose(lead, root, entry["parts"][0]["id"], "借条记载金额是多少")
    fields = {"statement": "借条记载金额为50万元", "uses": [prop["use"]]}
    fact = post(
        lead, root + "/propositions/" + prop["id"] + "/facts", fields, 1, expected=201
    )
    post(
        lead,
        root + "/facts/" + fact["id"] + "/decisions",
        fields
        | {"decision": "律师确认", "reason": "对照原文", "scope": "仅限借条记载"},
        1,
    )


def test_reasoning_workspace(request, space, runtime):
    migrate(space[0], "v18_reasoning")
    web = request.getfixturevalue("web")
    browser, url, users, _ = web
    with ExitStack() as stack:
        page, leader, case = case_with_sources(stack, web, runtime)
        assistant = Browser(runtime, users, "assistant").sign_in()
        stack.callback(assistant.logout)
        add(leader, case, "assistant", assistant)
        law = save(leader, case, LAW)
        confirmed_fact(leader, case)
        page.reload()
        click(page, "法律研究")
        click(page, "要件矩阵")
        button(page, "采用建议并编辑").first.click()
        expect(
            page.get_by_role("textbox", name="举证责任", exact=True)
        ).not_to_have_value("")
        page.get_by_label("诉讼请求").fill("返还借款本金50万元")
        page.get_by_label("争议焦点").fill("借款是否足额交付")
        page.get_by_label("法律要件").fill("借款实际交付金额")
        page.get_by_label("模拟规范").check()
        page.get_by_label("借条记载金额为50万元").check()
        page.get_by_text("核对事实依据 · 1 段").click()
        button(page, "定位原件").first.click()
        expect(page.get_by_text("第 1 / 3 页", exact=True)).to_be_visible()
        click(page, "返回要件矩阵")
        expect(page.get_by_label("借条记载金额为50万元")).to_be_checked()
        page.get_by_label("证据方向 · 合卷.pdf · 借条").select_option("support")
        page.get_by_label("证据方向 · 合卷.pdf · 银行").select_option("counter")
        page.get_by_label("证据缺口").fill("5万元差额待核")
        page.get_by_label("补证建议").fill("查找其他回单及收款确认")
        page.get_by_label("分析说明").fill("仅核对记载差异，实际交付情况待查。")
        click(page, "保存要件草稿")
        expect(button(page, "确认要件分析")).to_be_disabled()
        page.get_by_label("判断理由").fill("保留差额，继续核查")
        click(page, "确认要件分析")
        expect(page.get_by_text("已记录律师判断。", exact=True)).to_be_visible()
        page.reload()
        expect(button(page, "定位原件")).to_have_count(2)
        expect(
            page.get_by_role("link", name="核对官方原文", exact=False)
        ).to_have_attribute("href", LAW["url"])
        if os.environ.get("CASEAXIS_REASONING_PREVIEW") == "1":
            page.screenshot(
                path=Path(tempfile.gettempdir()) / "caseaxis-reasoning.png",
                full_page=True,
            )
        button(page, "定位原件").last.click()
        expect(page.get_by_text("第 2 / 3 页", exact=True)).to_be_visible()
        click(page, "返回要件矩阵")
        page.get_by_label("补证说明").fill("补充其他转账凭证")
        page.get_by_label("任务负责人").select_option(index=1)
        click(page, "派发补证")
        expect(page.get_by_text("补充其他转账凭证", exact=False)).to_contain_text(
            "待处理"
        )
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        click(page, "修订要件")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        click(page, "取消编辑")
        save(leader, case, dict(LAW, version="模拟修订版", previous_id=law["id"]))
        click(page, "刷新矩阵")
        expect(page.get_by_text("需复核", exact=True)).to_be_visible()
        expect(button(page, "确认要件分析")).to_have_count(0)
        expect(button(page, "派发补证")).to_have_count(0)
        other = account(stack, browser, url, users, "assistant")
        other.goto(page.url)
        expect(button(other, "案件概览")).to_be_visible(timeout=15000)
        expect(button(other, "要件矩阵")).to_have_count(0)
        expect(other.get_by_text("5万元差额待核", exact=False)).to_have_count(0)
