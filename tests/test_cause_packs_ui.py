"""管理员和主办使用互相独立的浏览器会话。"""

from contextlib import ExitStack

from playwright.sync_api import expect

from database.migrate import migrate
from tests.test_case_ui import account, click, dialog, enroll_accounts


def test_publish_and_confirm(request, space):
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v21_cause_packs")
    browser, url, users, engine = request.getfixturevalue("web")
    enroll_accounts(users, engine)
    with ExitStack() as stack:
        admin = account(stack, browser, url, users, "admin")
        admin.get_by_title("规则包管理", exact=True).click()
        click(admin, "创建新版本")
        admin.get_by_label("规则包名称").fill("借款专项复核指引")
        for label in ["保存草稿", "提交审核", "审核通过", "发布版本"]:
            click(admin, label)
            expect(admin.get_by_text(label + "成功。", exact=False)).to_be_visible()
        expect(admin.get_by_text("生效中 v2", exact=True)).to_be_visible()
        admin.set_viewport_size({"width": 390, "height": 844})
        assert admin.evaluate("document.documentElement.scrollWidth<=innerWidth")
        lead = account(stack, browser, url, users, "lead")
        expect(lead.get_by_title("规则包管理", exact=True)).to_have_count(0)
        click(lead, "新建案件")
        d = dialog(lead)
        d.get_by_label("案件名称").fill("模拟借款核验")
        cause = d.locator('[name="cause"]')
        kind = d.locator('[name="case_type"]')
        kind.select_option(label="合同纠纷")
        cause.select_option(label="买卖合同纠纷")
        expect(d.get_by_text("买卖合同履行核查", exact=False)).to_be_visible()
        kind.select_option(label="婚姻家庭纠纷")
        expect(cause.locator('option', has_text="离婚纠纷")).to_have_count(1)
        cause.select_option(label="离婚纠纷")
        expect(d.get_by_text("离婚案件综合核查", exact=False)).to_be_visible()
        kind.select_option(label="民间借贷")
        expect(cause).to_have_value("")
        cause.select_option(label="民间借贷纠纷")
        expect(d.get_by_text("借款专项复核指引 v2", exact=False)).to_be_visible()
        d.locator('[name="confirm_code"]').check()
        click(lead, "正式建案")
        expect(lead.get_by_role("heading", name="模拟借款核验")).to_be_visible()
        click(lead, "案件基本信息")
        expect(lead.get_by_text("民间借贷纠纷 · 主办已确认")).to_be_visible()
        click(admin, "停用规则包")
        expect(admin.get_by_text("停用规则包成功。", exact=False)).to_be_visible()
        lead.reload()
        expect(lead.get_by_text("匹配结果有变化")).to_be_visible()
        lead.set_viewport_size({"width": 390, "height": 844})
        click(lead, "编辑案件信息")
        expect(dialog(lead).get_by_text("移出或替换", exact=False)).to_be_visible()
        assert dialog(lead).evaluate("d=>d.scrollWidth<=d.clientWidth+1")
        dialog(lead).locator('[name="confirm_code"]').check()
        click(lead, "保存修改")
        expect(lead.get_by_text("适用历史 · 2 次")).to_be_visible()
        lead.get_by_text("适用历史 · 2 次").click()
        expect(lead.get_by_text("借款专项复核指引 v2", exact=False)).to_be_visible()
        assert lead.evaluate("document.documentElement.scrollWidth<=innerWidth")
