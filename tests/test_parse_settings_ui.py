from contextlib import ExitStack

from playwright.sync_api import expect

from tests.test_case_ui import account, click


def test_modes_ui(web):
    browser, url, users, _ = web
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        for label in ("纯本地模式", "智能混合模式", "手动指定模式", "云端高精度模式"):
            click(page, "系统设置")
            page.get_by_text(label, exact=True).click()
            click(page, "保存设置")
            page.reload()
            click(page, "系统设置")
            expect(page.get_by_role("radio", name=label)).to_be_checked()
            click(page, "取消")
