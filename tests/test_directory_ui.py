from contextlib import ExitStack

from playwright.sync_api import expect

from tests.test_case_ui import button, click, new_case
from tests.test_intake_ui import article, decide
from tests.test_parsing_ui import send
from tests.test_workflow_desktop import signed_in_page


def test_local_directory(web):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        page = signed_in_page(stack, browser, url, users)
        page.set_default_timeout(20000)
        new_case(page, "先出目录再核验")
        name, other = "微信聊天甲.txt", "微信聊天乙.txt"
        send(
            page,
            [
                (name, "附页说明请尽快确认已收到原件并签署回执".encode()),
                (other, "请尽快确认已收到原件并签署回执另附说明".encode()),
                ("待核.txt", "未核对的来源。".encode()),
            ],
        )
        for label in (name, other):
            decide(article(page, label), "CHECKED", "核对合成材料")
        click(article(page, name), "查看解析与复核")
        for label in (name, other):
            page.get_by_label("选择 " + label, exact=True).check()
        click(page, "预览解析 · 2 件")
        click(page, "开始解析")
        for label in (name, other):
            expect(
                page.get_by_role("button", name=label, exact=False)
                .filter(has_text="解析完成")
                .first
            ).to_be_visible(timeout=120000)
        click(page, "拆分与归并")
        expect(button(page, "新建草稿")).to_be_visible()
        with page.expect_response(
            lambda res: res.url.endswith("/parsing/plan"), timeout=245000
        ) as request:
            click(page, "AI 一键整理草稿")
        assert request.value.status == 200
        progress = page.get_by_role("progressbar", name="证据目录草稿整理进度")
        expect(progress).to_be_visible()
        expect(button(page, "正在整理草稿…")).to_be_disabled()
        expect(page.get_by_text("已用时", exact=False)).to_be_visible()
        expect(page.get_by_text("正在比较相似材料", exact=False)).to_be_visible(timeout=15000)
        expect(page.get_by_label("建议名称 1", exact=True)).to_be_visible(timeout=245000)
        expect(progress).to_have_count(0)
        expect(page.get_by_text("建议 1 组 · 已选 1 组", exact=True)).to_be_visible()
        expect(page.get_by_text("建议 1 · 2 处", exact=True)).to_be_visible()
        expect(page.get_by_text("待核.txt · 来源待核", exact=True)).to_be_visible()
        title = page.get_by_label("建议名称 1", exact=True)
        expect(title).not_to_have_value("")
        expect(page.get_by_text("本地 BGE-M3 比较", exact=False)).to_be_visible()
        title.fill("律师修订稿")
        click(page, "从这里拆分")
        click(page, "归入上一建议")
        expect(title).to_have_value("律师修订稿")
        page.get_by_label("摘要", exact=True).fill("核对收件记录")
        expect(button(page, "将所选组带入编排区")).to_be_disabled()
        for label in (name, other):
            page.get_by_label("本件核验依据").fill("核对合成原文")
            confirm = page.get_by_role(
                "button", name="核验并纳入 · " + label, exact=False
            )
            confirm.click()
            expect(confirm).to_have_count(0, timeout=20000)
        expect(button(page, "将所选组带入编排区")).to_be_enabled(timeout=20000)
        click(page, "将所选组带入编排区")
        expect(page.get_by_label("证据名称 1", exact=True)).to_have_value("律师修订稿")
        click(page, "保存草稿")
        expect(page.get_by_role("heading", name="复核草稿 · v1")).to_be_visible()
        click(page, "新建草稿")
        click(page, "打开草稿")
        expect(page.get_by_role("textbox", name="内容摘要", exact=True)).to_have_value(
            "核对收件记录"
        )
        expect(button(page, "提交律师复核")).to_have_count(0)
        expect(button(page, "确认生成证据条目")).to_be_visible()
        with page.expect_response(
            lambda response: (
                response.url.endswith("/drafts/confirm")
                and response.request.method == "POST"
            )
        ) as completed:
            click(page, "确认生成证据条目")
        assert completed.value.status == 200
        expect(page.get_by_text("正式条目 · 1", exact=True)).to_be_visible(
            timeout=20000
        )
        expect(page.get_by_text("内容摘要 · 核对收件记录", exact=True)).to_be_visible(
            timeout=20000
        )
