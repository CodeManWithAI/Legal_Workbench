from contextlib import ExitStack

from playwright.sync_api import expect, sync_playwright

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_case_ui import account, button, click
from tests.test_intake_flow import info
from tests.test_org_access import grant
from tests.test_workflow_hints_browser import seed


def test_generate_review_reject_and_add(kit, accounts, space):
    refs, _ = seed(kit)
    name, _ = space
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    with services(name, api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        page = account(
            stack, browser, url, {k: v.password for k, v in accounts.items()}, "lead"
        )
        page.set_default_timeout(25000)
        errors = []
        page.on("pageerror", lambda err: errors.append(err.name))
        page.goto(url + kit[2].removeprefix("/api/v1") + "?tab=证据材料库")
        click(page, "事实账本")
        page.route("**/organization/facts/generate", lambda route: route.abort(), times=1)
        click(page, "AI 一键生成事实账本")
        expect(page.get_by_text("服务暂不可用", exact=False)).to_be_visible()
        expect(button(page, "确认事实")).to_have_count(0)
        click(page, "重新载入")
        expect(page.get_by_text("待证命题 0 个", exact=False)).to_be_visible()
        with page.expect_response(
            "**/organization/facts/generate", timeout=250000
        ) as response:
            click(page, "AI 一键生成事实账本")
        assert response.value.status == 200
        receipt = response.value.json()["data"]
        assert (
            receipt["generated"] == receipt["evaluated"] == 6
            and receipt["model_groups"] > 0
        )
        expect(button(page, "AI 一键生成事实账本")).to_be_disabled()
        expect(page.get_by_text("工作前提", exact=True)).to_have_count(0)
        status = page.get_by_label("筛选事实状态")
        status.select_option(label="律师确认")
        expect(page.get_by_text("没有匹配的命题", exact=False)).to_be_visible()
        expect(button(page, "确认事实")).to_have_count(0)
        status.select_option(label="全部状态")
        page.get_by_role("button", name="条目1 · 约定或承诺", exact=False).click()
        review = page.locator("form").filter(has=button(page, "确认事实"))
        review.locator("textarea[name=statement]").fill("张某表示下周还款")
        with page.expect_response("**/organization/refs/" + refs[0]) as source:
            click(page, "定位原文 ↗")
        assert source.value.status == 200
        expect(page.locator("canvas")).to_be_visible(timeout=30000)
        click(page, "返回事实账本")
        expect(review.locator("textarea[name=statement]")).to_have_value("张某表示下周还款")
        review.locator("input[name=reason]").fill("保留原话中的相对时间")
        review.locator("input[name=scope]").fill("承诺陈述")
        click(review, "保存修改，待核实")
        expect(page.get_by_text("工作前提", exact=True)).to_have_count(0)
        expect(page.get_by_role("button", name="条目1 · 约定或承诺")).to_contain_text("待核实")
        page.get_by_text("律师核验与修订", exact=True).click()
        expect(review.locator("textarea[name=statement]")).to_have_value("张某表示下周还款")
        expect(review.locator("input[name=verify_uses]")).not_to_be_checked()
        review.locator("input[name=verify_uses]").check()
        review.locator("input[name=reason]").fill("核对原文")
        review.locator("input[name=scope]").fill("仅限陈述")
        click(review, "确认事实")
        expect(page.get_by_text("工作前提", exact=True)).to_be_visible()
        page.get_by_text("＋ 手动新增事实", exact=True).click()
        form = page.locator("form").filter(has=button(page, "保存新增事实"))
        form.locator("select[name=ref]").select_option(refs[0])
        expect(form.get_by_text("借款人张某，我下周还款。", exact=True)).to_be_visible()
        form.locator("input[name=question]").fill("是否已结清")
        form.locator("textarea[name=statement]").fill("待核实的结清信息")
        click(form, "保存新增事实")
        expect(page.get_by_role("heading", name="是否已结清")).to_be_visible()
        review.locator("input[name=reason]").fill("未见结清证明")
        review.locator("input[name=scope]").fill("仅限本案")
        click(review, "驳回事实")
        expect(
            page.locator("article")
            .filter(has_text="未见结清证明")
            .get_by_text("已驳回", exact=True)
            .first
        ).to_be_visible()
        page.reload()
        click(page, "事实账本")
        expect(button(page, "AI 一键生成事实账本")).to_be_disabled()
        expect(
            page.get_by_role("button", name="是否已结清", exact=False)
        ).to_contain_text("已驳回")
        status.select_option(label="律师确认")
        page.get_by_role("button", name="条目1 · 约定或承诺", exact=False).click()
        expect(page.get_by_text("工作前提", exact=True)).to_be_visible()
        page.get_by_text("事实修订历史", exact=True).click()
        expect(page.get_by_text("保留原话中的相对时间", exact=False)).to_be_visible()
        lead, _, case, _, paths, _ = kit
        assistant = info(lead, paths[0].split("/items/")[0])["uploader_id"]
        grant(lead, case, assistant, "read_original")
        reader = account(
            stack, browser, url, {k: v.password for k, v in accounts.items()}, "assistant"
        )
        reader.goto(url + case.removeprefix("/api/v1") + "?tab=证据材料库")
        click(reader, "事实账本")
        expect(reader.get_by_role("heading", name="待证命题")).to_be_visible()
        expect(button(reader, "AI 一键生成事实账本")).to_have_count(0)
        expect(reader.get_by_text("＋ 手动新增事实", exact=True)).to_have_count(0)
        expect(reader.get_by_text("律师核验与修订", exact=True)).to_have_count(0)
        assert not errors
