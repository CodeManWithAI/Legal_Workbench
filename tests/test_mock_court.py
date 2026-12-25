"""合成案件验证独立模拟法庭，不开通论证或模型。"""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_batch_facts import workspace
from tests.test_case_conflicts import prepare
from tests.test_case_ui import account, button, click
from tests.test_intake_flow import data, headers, info
from tests.test_org_access import grant


def test_mock_court(kit, accounts, space, monkeypatch):
    monkeypatch.delenv("CASEAXIS_ARGUMENTS", raising=False)
    lead, _, case, root, paths, _ = kit
    prepare(kit)
    before = workspace(lead, root)
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    users = {k: v.password for k, v in accounts.items()}
    with services(space[0], api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        page = account(stack, browser, url, users, "lead")
        errors, calls = [], []
        page.on("pageerror", lambda err: errors.append(err.name))
        page.on("request", lambda r: calls.append(1) if "/arguments/" in r.url else None)
        page.goto(url + case.removeprefix("/api/v1"))
        nav = page.get_by_role("navigation", name="主导航")
        click(nav, "模拟法庭")
        click(nav, "庭前准备")
        court = page.locator("[data-mock-court]")
        expect(court).to_be_visible(timeout=15000)
        expect(court).to_contain_text("当前未开启法律论证")
        expect(court).to_contain_text("本案有 3 条")
        page.get_by_label("本场争点").fill("测试争点")
        page.get_by_label("查找已确认事实").fill("合成事实1")
        expect(court.get_by_role("checkbox")).to_have_count(1)
        court.get_by_role("checkbox").check()
        if os.getenv("CASEAXIS_ARGUMENT_PREVIEW") == "1":
            page.screenshot(path=Path(tempfile.gettempdir()) / "caseaxis-court.png")
        click(court, "下一步 · 模拟开庭")
        expect(button(nav, "模拟开庭")).to_have_attribute("aria-current", "page")
        expect(button(page, "开始本场演练")).to_have_count(0)
        page.get_by_label("开庭陈述", exact=True).fill("模拟请求")
        click(nav, "举证质证")
        page.get_by_label("证明目的", exact=True).fill("核对合成交易")
        court.get_by_role("button", name="定位原文", exact=False).first.click()
        expect(page.locator("canvas")).to_be_visible(timeout=30000)
        click(page, "返回模拟法庭")
        expect(page.get_by_label("证明目的", exact=True)).to_have_value("核对合成交易")
        page.set_viewport_size({"width": 390, "height": 844})
        click(court, "下一步 · 法庭辩论")
        page.get_by_label("辩论意见").fill("请核对签名")
        click(court, "下一步 · 最后陈述")
        page.get_by_label("最后陈述", exact=True).fill("保留核查意见")
        click(court, "下一步 · 中立审查")
        expect(button(nav, "中立审查")).to_have_attribute("aria-current", "page")
        expect(court.get_by_role("combobox")).to_have_count(7)
        page.get_by_label("事实完整性").select_option(label="已核对")
        page.get_by_label("表述准确性").select_option(label="待核")
        page.get_by_label("待核事项和补证计划").fill("待核日期")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        click(court, "下一步 · 庭审复盘报告")
        with page.expect_response("**/organization/search"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(court).to_contain_text("未填写 1 项 · 已选事实 1 条 · 仍需核对 6 项")
        for phrase in ("模拟请求", "合成事实1", "请核对签名", "待核日期", "保留核查意见"):
            expect(court).to_contain_text(phrase)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert "测试争点" not in page.url
        assert not page.evaluate(
            "[localStorage, sessionStorage, history.state].some(x => JSON.stringify(x).includes('测试争点'))"
        )
        assert not calls and workspace(lead, root)["version"] == before["version"]
        report = page.url
        click(nav, "庭前准备")
        expect(page.get_by_label("本场争点")).to_have_value("测试争点")
        page.get_by_label("本场争点").fill("争点变更")
        expect(court).to_contain_text("已自查 0 / 7")
        ref = next(r["ref"] for r in before["records"] if r["kind"] == "use")
        data(lead.client.post(root + "/facts/manual", headers=headers(lead),
                              json={"statement": "新增材料", "question": "补充核查", "ref": ref}), 201)
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.get_by_text("材料或权限已更新", exact=False)).to_be_visible()
        expect(court).to_have_count(0)
        page.goto(report)
        expect(court.get_by_role("heading", name="庭审复盘报告")).to_be_visible()
        expect(court).not_to_contain_text("测试争点")
        assistant = info(lead, paths[0].split("/items/")[0])["uploader_id"]
        grant(lead, case, assistant, "read_original")
        reader = account(stack, browser, url, users, "assistant")
        reader.goto(report)
        expect(button(reader, "案件概览")).to_be_visible(timeout=15000)
        expect(button(reader, "模拟法庭")).to_have_count(0)
        expect(reader.locator("[data-mock-court]")).to_have_count(0)
        assert not errors and not calls
