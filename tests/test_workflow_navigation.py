"""EW-A/E 桌面回归。仅在读取进度时模拟部分失败、延迟和失权，其他操作走隔离库。"""

from contextlib import ExitStack
from copy import deepcopy

from playwright.sync_api import expect

from tests.test_case_ui import account, button, click, new_case
from tests.test_intake_ui import article, decide
from tests.test_parsing_ui import preview, send


def test_bundle_keeps_manual_draft(web):
    """真实单件三组。补纳入一处后，原手工稿的引用、改名和标签均不变。"""
    browser, url, users, _admin = web
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        page.set_default_timeout(20000)
        new_case(page, "异名三件合卷")
        name = "借款材料合卷.txt"
        titles = ["借款合同", "收据", "催款函"]
        quotes = ["借款合同：签字页。", "收据：附言。", "催款函：签收页。"]
        extra = "附页另行纳入。"
        send(page, [(name, "\n".join([*quotes, extra]).encode())])
        click(preview(page, name), "开始解析")
        panel = page.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text("建议 3 组", timeout=120000)
        expect(panel).to_contain_text("可集中处理 4 处")
        panel.get_by_label("选择当前范围可纳入内容").check()
        panel.get_by_text("查看整理明细", exact=False).click()
        panel.get_by_label("选用本段合格内容").last.uncheck()
        expect(panel).to_contain_text("已选 3 处 · 未选 1 处")
        panel.get_by_label("本次纳入依据").fill("核对三件合卷，附页另核")
        click(panel, "批量核验并纳入")

        names = page.get_by_label("证据名称 ")
        categories = page.get_by_placeholder("证据分类")
        tags = page.get_by_placeholder("标签，以逗号分隔")
        expect(names).to_have_count(3, timeout=20000)
        for i, (title, quote) in enumerate(zip(titles, quotes, strict=True)):
            expect(names.nth(i)).to_have_value(title)
            expect(categories.nth(i)).to_have_value(title)
            card = names.nth(i).locator("..")
            expect(card.get_by_text(quote, exact=True)).to_be_visible()
            expect(card).to_contain_text("拟证明事项建议")
            expect(card).to_contain_text("未知主体及归属待核")
        expect(tags.first).to_have_value("行为")
        names.nth(1).fill("人工核定的收据名")
        tags.nth(1).fill("人工标签")
        click(page, "保存草稿")
        version = page.get_by_text("复核草稿 · v1", exact=True)
        expect(version).to_be_visible(timeout=20000)
        draft_writes = []
        page.on(
            "request",
            lambda req: (
                draft_writes.append(req.url)
                if req.method == "POST" and "/organization/drafts" in req.url
                else None
            ),
        )
        click(page, "解析与复核")
        expect(panel).to_contain_text("可集中处理 1 处", timeout=20000)
        panel.get_by_label("选择当前范围可纳入内容").check()
        panel.get_by_label("本次纳入依据").fill("补核附页")
        click(panel, "批量核验并纳入")

        def check_draft():
            expect(version).to_be_visible(timeout=20000)
            expect(names).to_have_count(3)
            expect(names.nth(1)).to_have_value("人工核定的收据名")
            expect(tags.nth(1)).to_have_value("人工标签")
            expect(button(page, "回看原页")).to_have_count(3)
            for i, quote in enumerate(quotes):
                expect(
                    names.nth(i).locator("..").get_by_text(quote, exact=True)
                ).to_be_visible()
            # 新片段可由律师自行添加，但没有写入旧稿。
            choices = page.get_by_label("添加片段 3").locator("option")
            expect(choices.filter(has_text=extra)).to_have_count(1)
            assert not draft_writes

        check_draft()
        page.reload()
        page.get_by_text("办理指引与进度").click()
        click(page, "继续在办草稿")
        check_draft()


def test_guide_handles_late_partial_and_denied_reads(web):
    """同一真实案件中只拦截三次解析详情 GET。模拟迟到的读取、部分结果和失权。"""
    browser, url, users, _admin = web
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        page.set_default_timeout(20000)
        new_case(page, "多件进度与授权变化")
        first, second, third = "已解析件.txt", "仅核对件.txt", "未核对件.txt"
        send(
            page,
            [
                (first, "核对页首。\n核对附页。".encode()),
                (second, "来源核对后暂不解析。".encode()),
                (third, "待核对来源。".encode()),
            ],
        )
        jobs, errors = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "request",
            lambda req: (
                jobs.append(req.url)
                if req.method == "POST" and req.url.endswith("/parsing/batches")
                else None
            ),
        )
        for name in (first, second):
            decide(article(page, name), "CHECKED", "来源已核对")
        click(article(page, first), "查看解析与复核")
        page.get_by_label("选择 " + first, exact=True).check()
        click(page, "预览解析 · 1 件")
        click(page, "关闭预览")
        assert not jobs
        click(page, "预览解析 · 1 件")
        click(page, "开始解析")
        expect(page.get_by_role("region", name="整理结果")).to_contain_text(
            "可集中处理 2 处", timeout=120000
        )
        assert len(jobs) == 1

        # 先取得真实授权范围内的 GET 原响应，模拟测试只改读取状态和缺口。
        detail = "**/parsing/runs/*"
        with page.expect_response(detail) as observed:
            click(page, "证据条目")
        page.get_by_text("办理指引与进度").click()
        status = page.get_by_test_id("workflow-progress")
        select = page.get_by_label("办理材料")
        expect(status).to_contain_text("解析完成", timeout=20000)
        expect(status).to_contain_text("可集中处理 2 处")
        expect(status).to_contain_text("缺口 0 处")
        payload = deepcopy(observed.value.json())
        payload["data"].update(status="PARTIAL_SUCCESS", failed_parts=["模拟缺页"])
        select.select_option(label=second)
        expect(status).to_have_text("尚未解析")
        page.route(detail, lambda route: route.fulfill(json=payload), times=1)
        select.select_option(label=first)
        expect(status).to_contain_text("部分完成")
        expect(status).to_contain_text("缺口 1 处")
        select.select_option(label=third)
        expect(status).to_have_text("来源还需核对")

        # 在首件请求尚未返回时切到另一件，确认迟到响应或取消不能串件。
        held = []
        page.route(detail, held.append, times=1)
        with page.expect_request(detail) as pending:
            select.select_option(label=first)
        expect(status).to_have_text("正在读取进度…")
        select.select_option(label=second)
        expect(status).to_have_text("尚未解析")
        assert len(held) == 1 and held[0].request.url == pending.value.url
        held[0].fulfill(json=payload)
        page.evaluate(
            "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
        )
        expect(status).to_have_text("尚未解析")
        expect(button(page, "预览本件解析")).to_be_visible()

        def deny(route):
            assert route.request.method == "GET"
            route.fulfill(status=403, json={"error": {"message": "模拟查看权已撤回"}})

        page.route(detail, deny, times=1)
        select.select_option(label=first)
        expect(button(page, "重新载入")).to_be_visible()
        expect(status).to_have_count(0)
        expect(select).to_have_count(0)
        for name in (first, second, third):
            expect(page.get_by_text(name, exact=False)).to_have_count(0)
        assert len(jobs) == 1
        assert not errors
