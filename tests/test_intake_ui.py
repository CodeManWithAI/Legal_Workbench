from contextlib import ExitStack

from caseaxis.runtime import ROOT
from playwright.sync_api import expect

from tests.intake_samples import samples
from tests.test_case_ui import (
    account,
    add_member,
    button,
    click,
    enroll_accounts,
    new_case,
)


def material():
    return [
        {"name": name, "mimeType": "application/octet-stream", "buffer": buf}
        for name, buf in samples()
    ]


def fill(p, files, receiver=1):
    click(p, "新建收件单")
    p.get_by_label("选择材料").set_input_files(files)
    # 批次默认值与单件表单双列存在，先执行用户实际的一键应用。
    p.get_by_label("提供人").first.fill("模拟甲")
    p.get_by_label("实际接收人").first.select_option(index=receiver)
    p.get_by_label("接收时间").first.fill("2026-09-03T10:15")
    click(p, "一键应用到全部材料")
    rows = p.locator("fieldset > fieldset")
    if len(files) > 1:
        rows.nth(1).get_by_label("提供人").fill("模拟银行")
        receiver_field = rows.nth(1).get_by_label("实际接收人")
        receiver_field.select_option(index=2 if receiver_field.locator("option").count() > 2 else 1)
    if len(files) > 2:
        rows.nth(2).get_by_label("提供人").fill("模拟乙")


def logout_page(page):
    click(page, "退出登录")
    expect(page.get_by_role("textbox", name="账号", exact=True)).to_be_editable()


def test_draft(web):
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "收件表单演练")
        click(p, "团队与权限")
        add_member(p, "周晴 · 律师助理")
        click(p, "证据收件")
        expect(p.get_by_text("代理方 待确认", exact=False)).to_be_visible()
        p.get_by_text("补证与核查任务", exact=False).click()
        p.get_by_label("补证说明").fill("补交模拟回单")
        p.get_by_label("任务负责人").select_option(label="周晴")
        click(p, "派发补证")
        expect(p.get_by_text("补交模拟回单 · 待处理")).to_be_visible()
        fill(p, material())
        expect(p.locator("fieldset > fieldset").nth(1).get_by_label("提供人")).to_have_value("模拟银行")
        drop = p.locator("[data-drop]")
        for name in ("模拟.zip", "补交.pdf"):
            transfer = p.evaluate_handle(
                "(name)=>{const dt=new DataTransfer();dt.items.add(new File(['sample'],name));return dt}",
                name,
            )
            drop.dispatch_event("drop", {"dataTransfer": transfer})
            if name.endswith("zip"):
                expect(p.get_by_text("不支持的格式", exact=False)).to_be_visible()
        expect(p.get_by_text("请选择符合格式", exact=False)).to_have_count(0)
        expect(p.get_by_text("4. 补交.pdf")).to_be_visible()
        p.screenshot(path=str(ROOT / ".local/intake-draft.png"), full_page=True)
        logout_page(p)


def test_resume(web):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "传输中断演练")
        click(p, "证据收件")
        files = material()[2:]
        fill(p, files)
        sent = []

        def cut(route):
            sent.append(route.request.url.split("/")[-1])
            if sent == ["1", "2"]:
                route.abort()
            else:
                route.continue_()

        p.route("**/parts/*", cut)
        click(p, "确认来源并传输")
        expect(p.get_by_text("服务暂不可用", exact=False)).to_be_visible(timeout=20000)
        p.reload()
        p.get_by_role("button").filter(has_text="待提交").click()
        p.get_by_label("重选原文件续传").set_input_files(files)
        expect(button(p, "确认提交")).to_be_enabled(timeout=20000)
        assert sent == ["1", "2", "2"], sent
        p.evaluate("""() => {
            const send=window.fetch.bind(window)
            window.receipts=[]
            window.fetch=async (...args)=>{
                const response=await send(...args)
                if(response.url.endsWith('/submit')&&response.status===202){
                    window.receipts.push(response.status)
                    throw new TypeError('Network error after submit')
                }
                return response
            }
        }""")
        click(p, "确认提交")
        expect(p.get_by_text("回执号", exact=False)).to_be_visible(timeout=12000)
        assert p.evaluate("window.receipts") == [202]
        click(p, "退出登录")
        expect(p.get_by_role("heading", name="登录案轴")).to_be_visible()
        expect(p.get_by_text("回执号", exact=False)).to_have_count(0)


def article(page, name):
    return page.get_by_role("article").filter(has_text=name)


def decide(r, decision, reason):
    r.get_by_text("核对来源", exact=True).click()
    r.get_by_label("核对决定").select_option(decision)
    r.get_by_label("核对意见").fill(reason)
    click(r, "仅核对" if button(r, "仅核对").count() else "保存核对")
    expect(r.get_by_text(reason, exact=False)).to_be_visible()


def test_mixed_ui(web):
    browser, url, users, _admin = web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "模拟混合收件")
        click(p, "证据收件")
        files = material()[:1] + [
            {"name": "02.jpg", "mimeType": "image/jpeg", "buffer": b"\xff\xd8bad"},
            {"name": "03.png", "mimeType": "image/png", "buffer": b"bad"},
        ]
        fill(p, files)
        p.get_by_label("实际接收人").nth(1).select_option(index=1)
        click(p, "确认来源并传输")
        expect(button(p, "确认提交")).to_be_enabled(timeout=25000)
        button(p, "确认提交").focus()
        p.keyboard.press("Enter")
        r = article(p, "01-")
        expect(button(r, "下载只读原件")).to_be_visible(timeout=90000)
        expect(p.get_by_text("风险隔离", exact=True)).to_be_visible(timeout=30000)
        expect(p.get_by_text("检查失败", exact=True)).to_be_visible(timeout=30000)
        p.set_viewport_size({"width": 390, "height": 844})
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        r.get_by_text("整理材料", exact=True).click()
        r.get_by_label("分类").fill("模拟凭证")
        click(r, "保存整理")
        expect(r.get_by_text("分类 · 模拟凭证", exact=False)).to_be_visible()
        expect(r.get_by_label("分类")).to_have_value("模拟凭证")
        decide(r, "RETURN", "需要补正")
        expect(r.get_by_text("已退回，待补正", exact=True)).to_be_visible()
        click(r, "补交更正")
        p.get_by_label("更正原因").fill("补充清晰件")
        p.get_by_label("选择材料").set_input_files(files[:1])
        correction = p.locator("fieldset > fieldset").last
        correction.get_by_label("提供人").fill("模拟补交")
        correction.get_by_label("实际接收人").select_option(index=1)
        correction.get_by_label("接收时间").fill("2026-09-03T11:15")
        click(p, "确认来源并传输")
        expect(button(p, "确认提交")).to_be_enabled(timeout=20000)
        click(p, "确认提交")
        expect(p.get_by_text("补正自", exact=False)).to_be_visible()
        expect(button(p, "下载只读原件")).to_be_visible(timeout=60000)
        p.get_by_text("报告误传", exact=True).click()
        p.get_by_label("误传原因").fill("错案演练")
        click(p, "确认封锁")
        expect(p.get_by_text("已封锁", exact=True)).to_be_visible()
        expect(button(p, "下载只读原件")).to_have_count(0)
        logout_page(p)


def test_recheck_draft(web):
    """从文件选择器回到工作台时，未撤权保留表单，撤权后清除。"""
    from tests.test_case_ui import dialog, row, verify

    browser, url, users, admin = web
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        lead = account(stack, browser, url, users, "lead")
        new_case(lead, "选择文件期间授权变更")
        link = lead.url
        click(lead, "团队与权限")
        add_member(lead, "周晴 · 律师助理")
        click(row(lead, "周晴"), "授予上传权")
        verify(lead, users, "lead", "授予上传权")
        a = account(stack, browser, url, users, "assistant")
        a.goto(link)
        click(a, "证据收件")
        fill(a, material()[:1])
        with a.expect_response("**/intake-options") as res:
            a.evaluate("window.dispatchEvent(new Event('focus'))")
        assert res.value.status == 200
        assert "x-caseaxis-activity" not in res.value.request.headers
        expect(a.get_by_label("提供人")).to_have_value("模拟甲")
        click(row(lead, "周晴"), "撤销上传权")
        dialog(lead).get_by_label("操作原因").fill("模拟结束")
        verify(lead, users, "lead", "撤销上传权")
        a.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(a.get_by_text("暂无收件权限", exact=False)).to_be_visible()
        expect(a.get_by_label("提供人")).to_have_count(0)
        logout_page(lead)
        expect(a.get_by_text("01-模拟借条", exact=False)).to_have_count(0)


def test_legacy_ui(web):
    """仍连到 V0.2 进程时旧页面可用，不能误发新格式的授权。"""
    from tests.test_case_ui import dialog, row, verify

    browser, url, users, admin = web
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "旧服务切换演练")
        p.evaluate("""() => {
            const send=window.fetch.bind(window)
            window.fetch=async (...args)=>{
                const response=await send(...args)
                if(response.ok&&response.url.endsWith('/case-options')){
                    const data=await response.json()
                    delete data.data.evidence_intake
                    return Response.json(data)
                }
                return response
            }
        }""")
        click(p, "证据收件")
        expect(p.get_by_text("当前服务为 V0.2", exact=True)).to_be_visible()
        click(p, "团队与权限")
        add_member(p, "周晴 · 律师助理")
        expect(button(p, "授予整理权")).to_have_count(0)
        click(row(p, "周晴"), "授予上传权")
        expect(dialog(p).get_by_label("授权范围")).to_have_count(0)
        with p.expect_request(
            lambda r: r.url.endswith("/grants") and r.method == "POST"
        ) as sent:
            verify(p, users, "lead", "授予上传权")
        assert sent.value.post_data_json["scope"] == "case"
        expect(row(p, "周晴")).to_contain_text("已授权")
        logout_page(p)
