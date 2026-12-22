"""工作首页、授权范围、侧边栏和时间视图。仅使用隔离合成案件。"""
from contextlib import ExitStack

from playwright.sync_api import expect

from tests.test_case_ui import account, button, click, new_case
from tests.test_browser import shot


def test_desktop_navigation(web):
    browser, url, users, _ = web
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        errors = []
        page.on("pageerror", lambda err: errors.append(err.name))
        page.set_viewport_size({"width": 1366, "height": 768})
        expect(page.get_by_role("heading", name="工作首页")).to_be_visible()
        click(page, "收起导航")
        expect(button(page, "展开导航")).to_be_visible()
        click(page, "展开导航")
        click(page, "办案任务")
        expect(page.get_by_role("heading", name="办案任务")).to_be_visible()
        click(page, "工作首页")
        title = "付款凭证回查（合成）"
        new_case(page, title)
        expect(page.get_by_role("region", name="办理进度")).to_be_visible(timeout=15000)
        shot(page, "desk-overview")
        click(page, "← 返回我的案件")
        page.get_by_label("搜索案件").fill("凭证回查")
        click(page, "查询")
        click(page, title)
        nav = page.get_by_role("navigation", name="主导航")
        expect(nav.get_by_text("事实账本", exact=True)).to_have_count(0)
        click(page, "证据管理")
        click(page, "固定此组")
        click(page, "事实梳理")
        expect(button(nav, "原始材料")).to_be_visible()
        click(page, "取消固定")
        link = nav.get_by_role("link", name="案件时间轴")
        link.click()
        expect(page.get_by_role("heading", name="案件时间轴", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="证据材料库", exact=True)).to_have_count(0)
        expect(button(page, "时间轴")).to_have_attribute("aria-pressed", "true")
        page.get_by_label("时间口径").select_option(label="材料记录时间")
        click(page, "表格")
        expect(nav.get_by_role("link", name="事实账本")).to_have_attribute("aria-current", "page")
        click(page, "时间轴")
        expect(link).to_have_attribute("aria-current", "page")
        expect(page.get_by_label("时间口径")).to_have_value("材料记录时间")
        shot(page, "desk-timeline")
        click(page, "原始材料")
        expect(page.get_by_role("heading", name="原始材料", exact=True)).to_be_visible()
        expect(nav.get_by_role("link", name="案件时间轴")).to_have_count(0)
        click(page, "解析与复核")
        expect(button(page, "展开导航")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        expect(button(nav, "解析与复核")).to_have_attribute("aria-current", "page")
        expect(button(nav, "证据管理")).to_have_attribute("aria-expanded", "true")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.set_viewport_size({"width": 1366, "height": 768})
        expect(button(nav, "解析与复核")).to_be_hidden()
        click(page, "展开导航")
        click(page, "证据目录")
        expect(nav.get_by_role("link", name="证据目录")).to_have_attribute("aria-current", "page")
        click(page, "补证与核查任务")
        expect(button(page, "派发补证")).to_be_visible()
        expect(button(page, "前往收件")).to_be_visible()
        click(page, "← 返回我的案件")
        expect(page.get_by_label("搜索案件")).to_have_value("凭证回查")
        expect(button(page, title)).to_be_visible()
        assert not errors
