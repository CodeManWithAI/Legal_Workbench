"""EW-A/B/D/E。真实桌面浏览器，使用随机案件和合成文字。"""

import io
from contextlib import ExitStack

import pytest
from playwright.sync_api import expect
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from tests.test_case_ui import account, button, click, new_case
from tests.test_intake_ui import article, decide, logout_page
from tests.test_parsing_ui import preview, send
from tests.test_workflow_baseline import ordinary


def signed_in_page(stack, browser, url, users):
    # 四个场景共用一个隔离库。关闭浏览器前显式退出，释放本次测试的设备名额。
    page = account(stack, browser, url, users, "lead")
    stack.callback(logout_page, page)
    return page


def test_guide_resume(web):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        page = signed_in_page(stack, browser, url, users)
        page.set_default_timeout(20000)
        errors, writes = [], []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on(
            "request",
            lambda req: (
                writes.append(req.url)
                if req.method == "POST"
                and any(
                    req.url.endswith(suffix)
                    for suffix in [
                        "/batch-reviews",
                        "/batches",
                        "/drafts",
                        "/decisions",
                    ]
                )
                else None
            ),
        )
        new_case(page, "流程引导与续办")
        click(page, "证据目录")
        page.get_by_text("办理指引与进度").click()
        status = page.get_by_test_id("workflow-progress")
        expect(status).to_have_text("暂无可见原件", timeout=20000)
        expect(button(page, "去收件")).to_be_visible()
        name = "整理样本.txt"
        alt = "未解析附页.txt"
        send(
            page,
            [
                (
                    name,
                    "证据说明分为\n若干部分。\n已核校对说明。\n尚未支付人民币\n50万元。".encode(),
                ),
                (alt, "留待核对。".encode()),
                ("未办理说明.txt", "未办理材料。".encode()),
            ],
        )
        decide(article(page, name), "CHECKED", "测试材料上传")
        click(article(page, name), "定位到材料库")
        click(page, "关闭详情")
        page.get_by_text("办理指引与进度").click()
        select = page.get_by_label("办理材料")
        select.select_option(label=alt)
        expect(status).to_contain_text("来源还需核对")
        select.select_option(label=name)
        expect(button(page, "预览本件解析")).to_be_enabled(timeout=20000)
        writes.clear()
        click(page, "预览本件解析")
        click(page, "关闭预览")
        page.reload()
        expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible(
            timeout=25000
        )
        assert not writes
        page.get_by_label("选择 " + name, exact=True).check()
        click(page, "预览解析 · 1 件")
        click(page, "开始解析")
        panel = page.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text("5 个片段 → 3 个段落", timeout=120000)
        panel.get_by_text("查看整理明细", exact=False).click()
        panel.get_by_text("陈述与拟证明事项（1 段）").click()
        notes = panel.get_by_label("陈述依据")
        expect(notes).to_contain_text("否定表述")
        expect(notes).to_contain_text("尚未支付人民币50万元。")
        expect(notes.get_by_role("button")).to_have_count(2)
        notes.get_by_role("button").last.click()
        expect(page.get_by_test_id("parsed-text")).to_have_text("50万元。")
        panel.get_by_text("陈述与拟证明事项（1 段）").click()
        panel.get_by_text("展开 2 处原文与核验状态", exact=False).first.click()
        click(panel, "从此拆开")
        expect(panel).to_contain_text("5 个片段 → 4 个段落")
        click(panel, "还原段落")
        expect(panel).to_contain_text("5 个片段 → 3 个段落")
        # 先回到普通行。若停留在已选疑点，筛选会保留当前位置。
        panel.get_by_role("button").filter(has_text="对照原件").first.click()
        expect(page.get_by_test_id("parsed-text")).to_have_text("证据说明分为")
        panel.get_by_role("button").filter(has_text="查看疑点").click()
        expect(page.get_by_label("仅看问题")).to_be_checked()
        expect(panel).to_contain_text("查看疑点（2 段 · 0 项）")
        expect(page.get_by_test_id("parsed-text")).to_have_text("尚未支付人民币")
        page.get_by_label("仅看问题").uncheck()
        page.get_by_label("筛选解析片段").fill("若干部分")
        panel.get_by_label("选择当前范围可纳入内容").check()
        expect(panel).to_contain_text("已选 1 处 · 未选 4 处")
        page.get_by_label("筛选解析片段").fill("已核校对")
        expect(panel).to_contain_text("已选 0 处 · 未选 5 处")
        expect(page.get_by_test_id("source-text")).to_have_text(
            "已核校对说明。", timeout=20000
        )
        page.get_by_label("复核依据").fill("核对附页")
        click(page, "采纳")
        expect(button(page, "采纳")).to_have_count(0)
        click(page, "证据条目")
        page.get_by_text("办理指引与进度").click()
        expect(status).to_contain_text("已采纳，待纳入 1 处", timeout=20000)
        click(page, "核对纳入范围")
        expect(page.get_by_test_id("parsed-text")).to_have_text(
            "已核校对说明。", timeout=20000
        )
        panel.get_by_label("选择当前范围可纳入内容").check()
        expect(panel).to_contain_text("已选 3 处 · 未选 2 处")
        panel.get_by_label("本次纳入依据").fill("校对所选范围")
        click(panel, "批量核验并纳入")
        expect(page.get_by_label("证据名称 1")).to_have_value(name, timeout=20000)
        expect(page.get_by_text("拟证明事项建议", exact=False)).to_be_visible()
        read = button(page, "回看原页").first
        read.focus()
        page.keyboard.press("Enter")
        expect(page.get_by_test_id("source-text")).to_have_text(
            "证据说明分为", timeout=20000
        )
        button(page, "返回拆分与归并").focus()
        page.keyboard.press("Enter")
        expect(read).to_be_focused()
        page.route("**/organization/drafts", lambda route: route.abort(), times=1)
        click(page, "保存草稿")
        expect(button(page, "重新载入")).to_be_visible()
        writes.clear()
        page.reload()
        page.get_by_text("办理指引与进度").click()
        select.select_option(label=name)
        click(page, "整理已纳入内容")
        expect(button(page, "回看原页")).to_have_count(3)
        assert not writes
        button(page, "从此处分组").first.click()
        expect(page.get_by_label("证据名称 2")).to_be_visible()
        click(page, "并入上一组")
        expect(page.get_by_label("证据名称 2")).to_have_count(0)
        page.get_by_role("button").filter(has_text="撤销上次编排").click()
        page.get_by_label("证据名称 2").fill("仅附页")
        click(page, "保存草稿")
        expect(page.get_by_text("复核草稿 · v1", exact=True)).to_be_visible(
            timeout=20000
        )
        writes.clear()
        page.reload()
        page.get_by_text("办理指引与进度").click()
        select.select_option(label=name)
        click(page, "继续在办草稿")
        expect(page.get_by_label("证据名称 2")).to_have_value("仅附页")
        assert not writes
        assert not errors, errors


def test_paragraph_overlay(web):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        page = signed_in_page(stack, browser, url, users)
        page.set_default_timeout(20000)
        new_case(page, "同页连读回查")
        name = "三行.pdf"
        raw = io.BytesIO()
        pdf = Canvas(raw, pagesize=(595, 842), invariant=1)
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        pdf.setFont("STSong-Light", 20)
        lines = ["甲方尚未支", "付人民币 50", "万元。"]
        for i, line in enumerate(lines):
            pdf.drawString(80, 680 - i * 30, line)
        pdf.save()
        send(page, [(name, raw.getvalue())])
        click(preview(page, name), "开始解析")
        panel = page.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text("3 个片段 → 1 个段落", timeout=120000)
        expect(panel.get_by_label("选择当前范围可纳入内容")).to_be_disabled()
        expect(page.locator("canvas")).to_be_visible()
        active = page.get_by_test_id("region")
        others = page.get_by_test_id("related-region")
        expect(active).to_be_visible()
        expect(others).to_have_count(2)
        original = active.evaluate("el => parseFloat(el.style.top)")
        second = others.first.evaluate("el => parseFloat(el.style.top)")
        assert original < second
        panel.get_by_text("查看整理明细", exact=False).click()
        panel.get_by_text("展开 3 处原文与核验状态", exact=False).click()
        button(panel, "从此拆开").first.click()
        expect(others).to_have_count(0)
        click(panel, "还原段落")
        expect(others).to_have_count(2)
        page.get_by_role("button").filter(has_text=lines[1]).last.click()
        expect(page.get_by_test_id("parsed-text")).to_have_text(lines[1])
        expect(active).to_be_visible()
        assert active.evaluate("el => parseFloat(el.style.top)") == second


@pytest.mark.parametrize("n", [101])
def test_oversize_draft(web, n):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        page = signed_in_page(stack, browser, url, users)
        page.set_default_timeout(20000)
        new_case(page, "批量范围上限")
        name = "长附记.txt"
        send(page, [(name, "\n".join(ordinary(n)).encode())])
        click(preview(page, name), "开始解析")
        panel = page.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text("可集中处理 101 处", timeout=120000)
        panel.get_by_label("选择当前范围可纳入内容").check()
        panel.get_by_label("本次纳入依据").fill("校对附页")
        click(panel, "批量核验并纳入")
        expect(page.get_by_text("101 / 100 处原文", exact=True)).to_be_visible(
            timeout=30000
        )
        expect(button(page, "确认生成证据条目")).to_be_disabled()
        button(page, "从此处分组").last.click()
        expect(page.get_by_text("100 / 100 处原文", exact=True)).to_be_visible()
        expect(button(page, "确认生成证据条目")).to_be_enabled()
        click(page, "并入上一组")
        expect(page.get_by_text("101 / 100 处原文", exact=True)).to_be_visible()
        expect(button(page, "确认生成证据条目")).to_be_disabled()
        button(page, "从此处分组").last.click()
        confirm_and_trace(page, 2, 101, name, ordinary(n)[99])


def test_proposed_group_limit(web):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        page = signed_in_page(stack, browser, url, users)
        page.set_default_timeout(20000)
        new_case(page, "多件合卷上限")
        name = "合卷材料.txt"
        text = "\n".join(f"借款合同：附记第{i}份。" for i in range(1, 52))
        send(page, [(name, text.encode())])
        click(preview(page, name), "开始解析")
        panel = page.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text("建议 51 组", timeout=120000)
        panel.get_by_label("选择当前范围可纳入内容").check()
        panel.get_by_label("本次纳入依据").fill("校对合卷")
        click(panel, "批量核验并纳入")
        last = page.get_by_label("证据名称 51", exact=True)
        expect(last).to_have_value("借款合同", timeout=30000)
        expect(page.get_by_placeholder("证据分类").last).to_have_value("借款合同")
        expect(button(page, "确认生成证据条目")).to_be_disabled()
        expect(button(page, "回看原页")).to_have_count(51)
        button(page, "并入上一组").last.click()
        expect(last).to_have_count(0)
        expect(button(page, "确认生成证据条目")).to_be_enabled()
        expect(button(page, "回看原页")).to_have_count(51)
        page.get_by_role("button").filter(has_text="撤销上次编排").click()
        expect(last).to_have_value("借款合同")
        expect(button(page, "确认生成证据条目")).to_be_disabled()
        button(page, "并入上一组").last.click()
        confirm_and_trace(page, 50, 51, name, text.splitlines()[-1])


def confirm_and_trace(page, groups, parts, name, quote):
    expect(button(page, "提交律师复核")).to_have_count(0)
    expect(button(page, "确认生成证据条目")).to_be_visible(timeout=30000)
    page.get_by_placeholder("整理说明或决定依据").fill("对照原文和顺序")
    click(page, "确认生成证据条目")
    expect(page.get_by_text(f"正式条目 · {groups}", exact=True)).to_be_visible(
        timeout=60000
    )
    expect(button(page, "用本段建立命题")).to_have_count(parts)
    page.get_by_text(quote, exact=True).locator("..").get_by_role("button").filter(
        has_text=name
    ).click()
    expect(page.get_by_test_id("source-text")).to_have_text(quote)
    click(page, "返回证据条目")
    expect(button(page, "用本段建立命题")).to_have_count(parts)
