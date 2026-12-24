"""Chrome 验证移入、取消、旧链接与恢复。"""

from contextlib import ExitStack

from playwright.sync_api import expect

from tests.test_case_ui import account, button, click, dialog, new_case


def test_recycle_ui(web):
    browser, url, users, _ = web
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        title = "回收站合成合同纠纷"
        new_case(page, title)
        link = page.url
        click(page, "删除案件")
        expect(dialog(page)).to_contain_text(title)
        expect(dialog(page)).to_contain_text("CA-")
        click(dialog(page), "取消")
        expect(button(page, "删除案件")).to_be_focused()
        page.goto(url.rstrip("/") + "/cases")
        row = page.get_by_role("row").filter(has_text=title)
        click(row, "删除案件")
        expect(dialog(page)).to_contain_text(title)
        click(dialog(page), "取消")
        page.goto(url.rstrip("/") + "/cases?view=list")
        click(row, "删除案件")
        click(dialog(page), "移入回收站")
        expect(page.get_by_text("案件已移入回收站", exact=False)).to_be_visible()
        expect(button(page, title)).to_have_count(0)
        page.goto(link)
        expect(page.get_by_text("案件不存在或不可见")).to_be_visible()
        click(page, "我的案件")
        click(page, "回收站")
        expect(page.get_by_role("heading", name="案件回收站")).to_be_visible()
        page.reload()
        page.get_by_label("搜索案件").fill("合成合同")
        click(page, "查询")
        expect(page.get_by_text(title, exact=True)).to_be_visible()
        click(page, "恢复案件")
        expect(dialog(page)).to_contain_text(title)
        click(dialog(page), "确认恢复")
        expect(page.get_by_role("heading", name=title)).to_be_visible()
        expect(page.get_by_text("案件已恢复。")).to_be_visible()
        click(page, "操作记录")
        records = page.get_by_role("listitem")
        expect(records.filter(has_text="移入回收站")).to_have_count(1)
        expect(records.filter(has_text="恢复案件")).to_have_count(1)
        click(page, "我的案件")
        expect(button(page, title)).to_be_visible()
        click(page, "回收站")
        expect(page.get_by_text("回收站为空")).to_be_visible()
