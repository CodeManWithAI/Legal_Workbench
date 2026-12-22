"""EW-A/D/E 以真实桌面浏览器走完单件证据整理。"""

from contextlib import ExitStack
from time import perf_counter

import pytest
from playwright.sync_api import expect

from tests.test_case_ui import account, button, click, enroll_accounts, new_case
from tests.test_parsing_ui import preview, send
from tests.test_workflow_baseline import ordinary


@pytest.mark.parametrize("size", [10, 30])
def test_workflow(web, size):
    browser, url, users, admin = web
    if size == 10:
        enroll_accounts(users, admin)
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_viewport_size({"width": 1440, "height": 900})
        new_case(page, f"集中整理{size}")
        name = "附记核对.txt"
        send(
            page,
            [
                (
                    name,
                    (
                        "\n".join(
                            ordinary(size) + ["合同金额为50万元。", "尚未支付款项。"]
                        )
                    ).encode(),
                )
            ],
        )
        click(preview(page, name), "开始解析")
        expect(page.get_by_test_id("parsed-text")).to_be_visible(timeout=120000)
        panel = page.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text(f"可集中处理 {size} 处")
        expect(page.get_by_role("navigation", name="主导航")).to_be_visible()
        expect(page.get_by_role("navigation", name="证据办理流程")).to_have_count(0)
        start = perf_counter()
        panel.get_by_label("选择当前范围可纳入内容").check()
        expect(panel).to_contain_text("未选 2 处")
        panel.get_by_label("本次纳入依据").fill("核实附记，疑点保留")
        click(panel, "批量核验并纳入")
        expect(page.get_by_label("证据名称 1")).to_have_value(name, timeout=20000)
        print(
            "EW-D 集中纳入",
            size,
            "段，2点击 1填写，自动化秒",
            round(perf_counter() - start, 2),
            flush=True,
        )
        expect(
            page.get_by_text(f"共 1 组 · {size} 处原文", exact=False)
        ).to_be_visible()
        expect(button(page, "提交律师复核")).to_have_count(0)
        expect(button(page, "确认生成证据条目")).to_be_visible()
        page.get_by_placeholder("整理说明或决定依据").fill("核对所选片段及证明范围")
        click(page, "确认生成证据条目")
        expect(page.get_by_text("正式条目 · 1", exact=True)).to_be_visible()
        expect(page.get_by_text("合同金额为50万元。", exact=True)).to_have_count(0)
        assert not errors, errors
