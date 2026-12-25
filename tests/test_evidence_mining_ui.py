"""真实 Chrome、独立数据库与两件合成 PDF，全程本地规则。"""

import io
from contextlib import ExitStack

from playwright.sync_api import expect
from reportlab.pdfgen import canvas
from sqlalchemy import text

from database.migrate import migrate
from tests.support import Browser
from tests.test_case_team import add
from tests.test_case_ui import account, button, click, enroll_accounts, new_case
from tests.test_intake_ui import article, decide
from tests.test_org_access import grant
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_library import make_unit, review, search
from tests.test_parsing_ui import send


def paper(quote):
    buf = io.BytesIO()
    doc = canvas.Canvas(buf, invariant=1, pagesize=(600, 800))
    doc.setFont("STSong-Light", 16)
    doc.drawString(40, 610, quote)
    doc.save()
    return buf.getvalue()


def test_mine_review(request, space, runtime):
    migrate(space[0], "v17_fact_link")
    browser, url, users, admin = request.getfixturevalue("web")
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        page.set_default_timeout(20000)
        new_case(page, "本案核查借款交付")
        case = "/api/v1" + page.url.split("?")[0][len(url) :]
        leader = Browser(runtime, users, "lead").sign_in()
        helper = Browser(runtime, users, "assistant").sign_in()
        stack.callback(leader.logout)
        stack.callback(helper.logout)
        member = add(leader, case, "assistant", helper)
        grant(leader, case, member, "read_original")
        page.reload()
        click(page, "证据管理")
        click(page, "证据挖掘")
        expect(page.get_by_text("没有可查的本案片段", exact=False)).to_be_visible()
        files = {
            "借条.pdf": "借条记载借款金额 640,000 元。",
            "回单.pdf": "银行回单记载已转账 570,000 元。",
        }
        send(
            page,
            [(name, paper(quote)) for name, quote in files.items()]
            + [("未纳入.pdf", paper("其他借款 102,000 元。"))],
        )
        for name in files:
            decide(article(page, name), "CHECKED", "已核验合成材料")
        root = case + "/organization"
        groups = []
        for row in search(leader, root, view="workspace")["items"]:
            if row["original_name"] not in files:
                continue
            unit = make_unit(
                leader,
                root,
                row["id"],
                quote=files[row["original_name"]],
                box=[0.05, 0.195, 0.9, 0.07],
            )
            review(leader, root, row["id"], unit)
            groups.append([unit])
        approve(leader, root, submit_draft(leader, root, groups))
        click(page, "证据挖掘")
        expect(page.get_by_text("查看输入原文", exact=False)).to_contain_text("2 / 2")
        expect(button(page, "确认并启动本案初查")).to_be_disabled()
        with admin.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM mining_run")) == 0
        interrupted = []

        def interrupt_once(route):
            if route.request.method == "GET" and not interrupted:
                interrupted.append(True)
                route.abort()
            else:
                route.continue_()

        page.route("**/organization/mining/*", interrupt_once)
        for action in ["批准专项核查", "跳过专项"]:
            if action == "跳过专项":
                click(page, "新建挖掘计划")
            page.get_by_role("textbox", name="待证事项", exact=True).fill(
                "借款是否足额交付"
            )
            page.get_by_label("已核对待证事项", exact=False).check()
            click(page, "确认并启动本案初查")
            if action == "批准专项核查":
                expect(page.get_by_text("4 秒后自动重试", exact=False)).to_be_visible()
            expect(button(page, action)).to_be_visible(timeout=90000)
            bar = page.get_by_role("progressbar", name="初查进度")
            expect(bar).to_have_attribute("aria-valuemax", "6")
            expect(bar).to_have_attribute("aria-valuenow", "6")
            expect(page.get_by_text("初查已结束。", exact=False)).to_be_visible()
            page.reload()
            expect(button(page, action)).to_be_visible()
            expect(page.get_by_role("button", name="初查 · C")).to_have_count(6)
            click(page, action)
            expect(
                page.get_by_role("heading", name="可复核", exact=False)
            ).to_be_visible(timeout=90000)
            expect(page.get_by_role("button", name="专项 · C")).to_have_count(
                1 if action == "批准专项核查" else 0
            )
            if action == "批准专项核查":
                bar = page.get_by_role("progressbar", name="专项进度")
                expect(bar).to_have_attribute("aria-valuenow", "1")
                expect(bar).to_have_attribute("aria-valuemax", "1")
            page.get_by_role("button", name="初查 · C05").click()
            expect(
                page.get_by_text("两处记载相差 70,000.00 元", exact=False)
            ).to_be_visible()
            expect(button(page, "定位原件")).to_have_count(2)
            button(page, "定位原件").first.click()
            expect(page.get_by_role("region", name="原件详情")).to_be_visible()
            click(page, "返回证据挖掘")
            expect(
                page.get_by_text("两处记载相差 70,000.00 元", exact=False)
            ).to_be_visible()
            page.get_by_label("复核理由").fill("已对照两份原件，待查分付")
            click(page, "采纳")
            expect(page.get_by_text("已采纳", exact=True)).to_be_visible()
        with admin.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM mining_run")) == 2
            assert db.scalar(text("SELECT count(*) FROM mining_review")) == 2
            assert db.scalar(text("SELECT count(*) FROM fact_version")) == 0
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_text("转为事实候选", exact=True).click()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        other = account(stack, browser, url, users, "assistant")
        other.goto(page.url)
        expect(
            other.get_by_role("heading", name="原始材料", exact=True)
        ).to_be_visible()
        expect(button(other, "证据挖掘")).to_have_count(0)
        expect(other.get_by_label("挖掘运行历史")).to_have_count(0)
        page.set_viewport_size({"width": 1400, "height": 930})
        statement = "借条与回单分别记载64万元和57万元"
        page.get_by_label("候选事实表述").fill(statement)
        page.get_by_label("原始时间表述（可选）").fill("2026年11月15日")
        for i in (1, 2):
            page.get_by_label(f"拟定用途 {i}").select_option("正向")
        click(page, "送至事实账本核验")
        expect(page.get_by_text("主办送核", exact=False)).to_be_visible()
        expect(page.get_by_text("工作前提", exact=True)).to_have_count(0)
        expect(button(page, "定位原文 ↗")).to_have_count(2)
        form = page.locator("form").filter(has=button(page, "确认事实"))
        expect(form.locator("textarea[name=statement]")).to_have_value(statement)
        form.locator("input[name=verify_uses]").check()
        form.locator("input[name=reason]").fill("已核对两份原文")
        form.locator("input[name=scope]").fill("仅限原文记载，差额仍待核")
        click(form, "确认事实")
        expect(page.get_by_text("工作前提", exact=True)).to_be_visible()
        click(page, "关闭详情")
        click(page, "时间轴")
        expect(page.locator("li").filter(has_text=statement).first).to_contain_text(
            "2026年11月15日"
        )
        if not page.get_by_title("证据图谱", exact=True).is_visible():
            click(page, "证据管理")
        page.get_by_title("证据图谱", exact=True).click()
        page.get_by_label("节点类型").select_option("fact")
        expect(page.get_by_text("事实关联", exact=True).first).to_be_visible()
        expect(
            page.get_by_role("heading").filter(has_text=statement).first
        ).to_be_visible()
        button(page, "定位原件").first.click()
        expect(page.get_by_role("region", name="原件详情")).to_be_visible()
