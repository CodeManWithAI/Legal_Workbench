from contextlib import ExitStack
from uuid import uuid4

from caseaxis.runtime import ROOT
from playwright.sync_api import expect
from sqlalchemy import text

from database.seeds.demo import PEOPLE, enroll
from tests.test_browser import sign_in
from tests.test_cases import extra


def button(page, label):
    return page.get_by_role("button", name=label, exact=True)


def click(page, label):
    # 只通过用户可见的菜单切页。旧业务场景仍使用原有模块名。
    names = {"案件信息": "案件基本信息", "原始文件": "原始材料", "证据条目": "证据目录"}
    label = names.get(label, label)
    groups = {
        "案件资料": ("案件基本信息",),
        "证据管理": ("证据收件", "原始材料", "解析与复核", "拆分与归并", "证据目录"),
        "事实梳理": ("事实账本", "案件时间轴", "来源分组", "冲突核查"),
        "协作与管理": ("团队与权限", "操作记录", "成本与用量", "补证与核查任务"),
    }
    for group, items in groups.items():
        if label not in items:
            continue
        nav = page.get_by_role("navigation", name="主导航")
        expect(nav).to_be_visible(timeout=15000)
        dest = nav.get_by_title(label, exact=True)
        if not dest.is_visible():
            toggle = button(nav, group)
            if toggle.is_visible() and toggle.get_attribute("aria-expanded") == "false":
                toggle.click()
        dest.click()
        return
    button(page, label).click()


def dialog(page):
    return page.get_by_role("dialog")


def open_case(page, title):
    click(page, title)
    expect(button(page, "案件概览")).to_be_visible()


def account(stack, browser, url, users, key):
    ctx = stack.enter_context(
        browser.new_context(viewport={"width": 1400, "height": 910})
    )
    page = ctx.new_page()
    page.set_default_timeout(7000)
    page.goto(url)
    # 冷启动或重启时等待登录页完成初始化，再按原操作超时验证交互。
    expect(page.get_by_role("textbox", name="账号", exact=True)).to_be_editable(
        timeout=20000
    )
    sign_in(page, users, key)
    return page


def new_case(page, title):
    click(page, "新建案件")
    dialog(page).get_by_label("案件名称").fill(title)
    click(page, "正式建案")
    expect(page.get_by_role("heading", name=title)).to_be_visible()


def test_create_and_edit(web):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        click(p, "新建案件")
        p.keyboard.press("Escape")
        expect(button(p, "新建案件")).to_be_focused()
        new_case(p, "一审模拟借贷")
        link = p.url
        expect(p.get_by_text("案件已创建。")).to_be_visible()
        expect(p.get_by_text("待确认", exact=True)).to_have_count(3)
        click(p, "编辑案件信息")
        d = dialog(p)
        d.get_by_label("诉讼阶段").select_option(label="一审")
        d.get_by_label("客户目标").fill("核实交付金额")
        click(p, "保存修改")
        expect(p.get_by_text("核实交付金额")).to_be_visible()
        p.reload()
        expect(p.get_by_text("核实交付金额")).to_be_visible()
        click(p, "编辑案件信息")
        dialog(p).get_by_label("客户目标").fill("")
        click(p, "保存修改")
        expect(p.get_by_text("待确认", exact=True)).to_have_count(3)
        p.set_viewport_size({"width": 390, "height": 844})
        for name in ("团队与权限", "操作记录", "案件基本信息", "案件概览"):
            click(p, name)
            expect(
                p.locator('[aria-current="page"]').filter(has_text=name)
            ).to_be_visible()
            assert p.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )
        p.goto(link)
        click(p, "← 返回我的案件")
        click(p, "新建案件")
        d = dialog(p)
        d.get_by_label("案件名称").fill("其他律师主办")
        d.get_by_label("主办律师").select_option(label="宋川")
        click(p, "正式建案")
        expect(p.get_by_text("你未加入办案团队", exact=False)).to_be_visible()
        expect(button(p, "其他律师主办")).to_have_count(0)


def add_member(p, name):
    click(p, "添加成员")
    dialog(p).get_by_label("选择成员").select_option(label=name)
    click(p, "确认添加")
    expect(p.get_by_text("添加成员成功。")).to_be_visible()


def row(p, name):
    return p.get_by_role("listitem").filter(has_text=name)


def verify(p, users, key, action):
    d = dialog(p)
    d.get_by_label("本人登录密码").fill(users[key])
    click(d, action)
    expect(d).to_have_count(0)


def enroll_accounts(users, admin):
    for key in PEOPLE:
        if key not in users:
            users[key] = uuid4().hex
            assert enroll(admin, key, users.__getitem__)


def test_seven_accounts(web):
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    with admin.begin() as db:
        foreign = extra(db, external=True)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        expect(button(p, "异所案件")).to_have_count(0)
        expect(p.get_by_text("YH-2026-001")).to_be_visible()
        title = "清和借款纠纷（验证）"
        new_case(p, title)
        link = p.url
        click(p, "证据收件")
        expect(p.get_by_text("暂无收件记录")).to_be_visible()
        click(p, "团队与权限")
        add_member(p, "林书瑶 · 协办律师")
        add_member(p, "周晴 · 律师助理")
        click(row(p, "周晴"), "授予上传权")
        click(dialog(p), "取消")
        click(row(p, "周晴"), "授予上传权")
        d = dialog(p)
        pwd = d.get_by_label("本人登录密码")
        pwd.fill(uuid4().hex)
        click(d, "授予上传权")
        expect(d.get_by_role("alert")).to_contain_text("密码不正确")
        expect(pwd).to_have_value("")
        verify(p, users, "lead", "授予上传权")
        expect(row(p, "周晴")).to_contain_text("已授权")
        click(row(p, "周晴"), "撤销上传权")
        d.get_by_label("操作原因").fill("权限调整")
        verify(p, users, "lead", "撤销上传权")
        expect(row(p, "周晴")).to_contain_text("已撤销")
        click(row(p, "周晴"), "授予上传权")
        verify(p, users, "lead", "授予上传权")
        expect(row(p, "周晴")).to_contain_text("已授权")
        expect(row(p, "林书瑶")).to_contain_text("未授权")
        p.screenshot(path=str(ROOT / ".local/case-v02-team.png"), full_page=True)
        for key in ("ops", "admin", "observer", "successor", "assistant", "counsel"):
            with ExitStack() as local:
                z = account(local, browser, url, users, key)
                if key in ("assistant", "counsel"):
                    open_case(z, title)
                    expect(button(z, "编辑案件信息")).to_have_count(0)
                    click(z, "团队与权限")
                    expect(button(z, "添加成员")).to_have_count(0)
                    expect(
                        z.get_by_text(
                            "上传 · 已授权" if key == "assistant" else "上传 · 未授权"
                        )
                    ).to_be_visible()
                    click(z, "操作记录")
                    expect(z.get_by_text("暂无记录")).to_be_visible()
                    click(z, "证据收件")
                    expect(
                        z.get_by_text(
                            "暂无收件记录" if key == "assistant" else "暂无收件权限",
                            exact=False,
                        )
                    ).to_be_visible()
                else:
                    expect(button(z, title)).to_have_count(0)
                    z.goto(link)
                    expect(z.get_by_text("案件不存在或不可见")).to_be_visible()
                click(z, "退出登录")
                expect(z.get_by_role("heading", name="登录案轴")).to_be_visible()
        click(p, "主办交接")
        d.get_by_label("接任律师").select_option(label="宋川 · 主办律师")
        d.get_by_label("操作原因").fill("主办轮换")
        verify(p, users, "lead", "确认交接")
        expect(p.get_by_text("交接已完成", exact=False)).to_be_visible()
        expect(p.get_by_text("YH-2026-001")).to_be_visible()
        expect(button(p, title)).to_have_count(0)
        p.goto(link)
        expect(p.get_by_text("案件不存在或不可见")).to_be_visible()
        n = account(stack, browser, url, users, "successor")
        open_case(n, title)
        click(n, "团队与权限")
        expect(row(n, "周晴")).to_contain_text("已暂停")
        click(row(n, "周晴"), "确认授权")
        verify(n, users, "successor", "确认授权")
        expect(row(n, "周晴")).to_contain_text("已授权")
        click(n, "操作记录")
        expect(n.get_by_text("主办轮换", exact=False)).to_be_visible()
        expect(n.get_by_text("创建案件", exact=False)).to_be_visible()
        n.reload()
        expect(n.get_by_text("重新确认授权", exact=False)).to_be_visible()
        click(n, "案件概览")
        n.locator("summary").filter(has_text="案件基本信息与团队").click()
        expect(n.get_by_role("heading", name="案件基本信息")).to_be_visible()
        n.screenshot(path=str(ROOT / ".local/case-v02-overview.png"), full_page=True)
        n.goto(url + "/cases/" + foreign)
        expect(n.get_by_text("案件不存在或不可见")).to_be_visible()
        expect(n.get_by_text("异所案件")).to_have_count(0)
        with admin.connect() as db:
            cid = link.split("/")[-1]
            assert (
                db.scalar(
                    text(
                        "SELECT count(*) FROM case_grant WHERE case_id=:c AND state='active' AND prior_grant_id IS NOT NULL"
                    ),
                    {"c": cid},
                )
                == 1
            )
            assert (
                db.scalar(
                    text(
                        "SELECT count(*) FROM case_audit WHERE case_id=:c AND action='handover' AND outcome='ok'"
                    ),
                    {"c": cid},
                )
                == 1
            )


def test_removed_member_open_page(web):
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        title = "移除成员时的旧页面"
        new_case(p, title)
        link = p.url
        click(p, "团队与权限")
        add_member(p, "周晴 · 律师助理")
        click(row(p, "周晴"), "授予上传权")
        verify(p, users, "lead", "授予上传权")
        expect(row(p, "周晴")).to_contain_text("已授权")
        other = account(stack, browser, url, users, "assistant")
        open_case(other, title)
        click(row(p, "周晴"), "移除成员")
        dialog(p).get_by_label("操作原因").fill("协作结束")
        verify(p, users, "lead", "移除成员")
        expect(p.get_by_text("移除成员成功。")).to_be_visible()
        expect(row(p, "周晴")).to_have_count(0)
        click(other, "操作记录")
        for _ in range(2):
            expect(other.get_by_text("案件不存在或不可见")).to_be_visible()
            expect(other.get_by_text(title)).to_have_count(0)
            other.goto(link)
        add_member(p, "周晴 · 律师助理")
        expect(row(p, "周晴")).to_contain_text("未授权")


def test_handover_without_receipt(web):
    """交接事务已成功，但原主办没有收到回执。"""
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "successor")
        title = "交接回执丢失验证"
        new_case(p, title)
        cid = p.url.split("/")[-1]
        click(p, "团队与权限")
        click(p, "主办交接")
        dialog(p).get_by_label("接任律师").select_option(index=1)
        dialog(p).get_by_label("操作原因").fill("轮班")
        # 使用浏览器自身的 HTTPS 连接，仅对已成功的交接模拟丢失响应。
        p.evaluate("""() => {
            const send = window.fetch.bind(window)
            window.receipts = []
            window.fetch = async (...args) => {
                const response = await send(...args)
                if (response.url.endsWith('/handover') && response.status === 200) {
                    window.receipts.push((await response.json()).request_id)
                    throw new TypeError('Network error after handover')
                }
                return response
            }
        }""")
        verify(p, users, "successor", "确认交接")
        expect(p.get_by_text("案件不存在或不可见")).to_be_visible()
        expect(p.get_by_text("请由接任人核对操作记录", exact=False)).to_be_visible()
        expect(p.get_by_text(title)).to_have_count(0)
        expect(p.get_by_text("交接已完成", exact=False)).to_have_count(0)
        with admin.connect() as db:
            requests = db.scalars(
                text("""SELECT request_id FROM case_audit WHERE case_id=:cid
                    AND action='handover' AND outcome='ok'"""),
                {"cid": cid},
            ).all()
            receipts = p.evaluate("window.receipts")
            assert len(receipts) == 1 and [str(x) for x in requests] == receipts
