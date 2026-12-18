"""PRD §21.10 真实 Chrome、一案三件、重新登录及独立业务服务重启。"""

import json
from contextlib import ExitStack
from datetime import datetime
from hashlib import sha256

import pytest
from caseaxis.runtime import ROOT
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_browser import sign_in
from tests.test_case_ui import (
    account,
    add_member,
    button,
    click,
    dialog,
    enroll_accounts,
    new_case,
    row,
    verify,
)
from tests.test_intake_ui import article, decide, fill, material


def first(page):
    page.get_by_role("button").filter(has_text="已提交").first.click()
    expect(page.get_by_role("article").first).to_be_visible(timeout=15000)


def test_restart(space, runtime, users, request):
    if not request.config.getoption("--live"):
        pytest.skip("使用 verify 启动独立业务服务")
    name, admin = space
    enroll_accounts(users, admin)
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    files = material()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        with services(name, api, port), ExitStack() as stack:
            wait_port(port)
            p = stack.enter_context(browser.new_context()).new_page()
            p.goto(url)
            sign_in(p, users, "lead", wrong=True)
            sign_in(p, users, "lead")
            title = "模拟借贷收件复核"
            new_case(p, title)
            link = p.url
            cid = link.split("/")[-1].split("?")[0]
            click(p, "团队与权限")
            add_member(p, "周晴 · 律师助理")
            add_member(p, "林书瑶 · 协办律师")
            for role in [
                "admin",
                "ops",
                "observer",
                "successor",
                "counsel",
                "assistant",
            ]:
                z = account(stack, browser, url, users, role)
                z.goto(link)
                if role in ["assistant", "counsel"]:
                    click(z, "证据收件")
                    expect(z.get_by_text("暂无收件权限", exact=False)).to_be_visible()
                    expect(button(z, "新建收件单")).to_have_count(0)
                else:
                    expect(z.get_by_text("案件不存在或不可见")).to_be_visible()
                if role == "assistant":
                    a = z
                elif role == "successor":
                    n = z
                else:
                    click(z, "退出登录")
            click(row(p, "周晴"), "授予上传权")
            verify(p, users, "lead", "授予上传权")
            a.reload()
            fill(a, files)
            sent = []

            def disconnect(route):
                part = route.request.url.split("/")[-1]
                sent.append(part)
                if part == "2" and sent.count("2") == 1:
                    route.abort()
                else:
                    route.continue_()

            a.route("**/parts/*", disconnect)
            click(a, "确认来源并传输")
            expect(a.get_by_text("服务暂不可用", exact=False)).to_be_visible(
                timeout=25000
            )
            a.reload()
            a.get_by_role("button").filter(has_text="待提交").click()
            article(a, "03-").get_by_label("重选原文件续传").set_input_files(files[2:])
            expect(button(a, "确认提交")).to_be_enabled(timeout=20000)
            assert sent.count("1") == 3 and sent.count("2") == 2, sent
            a.evaluate("""() => {
                const send=window.fetch.bind(window)
                window.fetch=async (...args)=>{
                    const res=await send(...args)
                    if(res.url.endsWith('/submit')&&res.status===202){
                        const replay=await send(...args)
                        window.retried=replay.status===202&&(await res.json()).data.batch_id===(await replay.json()).data.batch_id
                        window.fetch=send
                        throw new TypeError('Lost response')
                    }
                    return res
                }
            }""")
            click(a, "确认提交")
            expect(a.get_by_text("回执号", exact=False)).to_have_count(3, timeout=18000)
            assert a.evaluate("window.retried")
            expect(button(a, "下载只读原件")).to_have_count(0)
            expect(a.get_by_text("核对来源", exact=True)).to_have_count(0)
            click(p, "证据收件")
            first(p)
            expect(button(p, "下载只读原件")).to_have_count(3, timeout=100000)
            for f in files:
                decide(article(p, f["name"]), "CHECKED", "模拟来源已对照")
            click(a, "返回收件列表")
            fill(a, files[1:2])
            a.get_by_label("提供人").fill("模拟再次交付")
            click(a, "确认来源并传输")
            expect(button(a, "确认提交")).to_be_enabled(timeout=25000)
            click(a, "确认提交")
            expect(a.get_by_text("回执号", exact=False)).to_have_count(1)
            click(p, "返回收件列表")
            first(p)
            expect(p.get_by_text("本次独立核对", exact=False)).to_be_visible()
            expect(button(p, "下载只读原件")).to_be_visible(timeout=60000)
            click(p, "团队与权限")
            click(p, "主办交接")
            dialog(p).get_by_label("接任律师").select_option(label="宋川 · 主办律师")
            dialog(p).get_by_label("操作原因").fill("模拟交接")
            verify(p, users, "lead", "确认交接")
            a.reload()
            expect(a.get_by_text("暂无收件权限", exact=False)).to_be_visible()
            n.goto(link)
            click(n, "团队与权限")
            click(row(n, "周晴"), "确认授权")
            verify(n, users, "successor", "确认授权")
            a.reload()
            expect(button(a, "新建收件单")).to_be_visible()
            for page in (a, n):
                click(page, "退出登录")
                expect(page.get_by_role("heading", name="登录案轴")).to_be_visible()
        # 仅 TCP 端口可连接不能说明同源 HTTPS 代理、登录接口都已就绪。
        # 先结束旧浏览器连接，再按桌面启动流程检查实际接口。
        browser.close()
        with services(name, api, port), ExitStack() as after:
            wait_port(port)
            browser = pw.chromium.launch(channel="chrome", headless=True)
            probe = browser.new_page()
            response = probe.goto(url + "/api/v1/auth/bootstrap")
            assert (
                response
                and response.status == 200
                and response.json()["data"]["csrf_token"]
            )
            probe.close()
            p = account(after, browser, url, users, "successor")
            p.goto(link)
            click(p, "证据收件")
            p.get_by_role("button").filter(has_text="已提交").nth(1).click()
            expect(p.get_by_text("收件已核对，待解析", exact=True)).to_have_count(3)
            expect(p.get_by_text("上传人 周晴", exact=False)).to_be_visible()
            for f in files:
                r = article(p, f["name"])
                expect(r.get_by_text("模拟来源已对照", exact=False)).to_be_visible()
                with p.expect_download() as d:
                    click(r, "下载只读原件")
                assert d.value.path().read_bytes() == f["buffer"]
            p.screenshot(path=str(ROOT / ".local/intake-restart.png"), full_page=True)
            click(p, "操作记录")
            expect(p.get_by_text("读取原件", exact=False).first).to_be_visible()
            with admin.connect() as db:
                args = {"c": cid}
                receipts = db.execute(
                    text("""SELECT i.original_name,i.sha256,i.receipt_no,i.received_at,
                    i.receiver_id,m.membership_id,i.source_check,i.duplicate_of_id,i.provider_name
                    FROM intake_item i JOIN intake_submission b ON i.submission_id=b.id
                    JOIN case_member m ON b.uploader_id=m.id WHERE i.case_id=:c
                    ORDER BY b.created_at,i.original_name"""),
                    args,
                ).all()
                assert len(receipts) == 4 and len({i.receipt_no for i in receipts}) == 4
                assert receipts[-1].duplicate_of_id and not receipts[-1].source_check
                assert (
                    receipts[1].provider_name == "模拟银行"
                    and receipts[-1].provider_name == "模拟再次交付"
                )
                for j, i in enumerate(receipts[:3]):
                    assert (
                        i.sha256 == sha256(files[j]["buffer"]).hexdigest()
                        and i.source_check == "CHECKED"
                    )
                    assert (i.receiver_id == i.membership_id) == (j == 1)
                    assert i.received_at == datetime.fromisoformat(
                        "2026-09-03T10:15:00+08:00"
                    )
                ids = db.execute(
                    text("""SELECT action,request_id FROM case_audit WHERE case_id=:c
                    AND outcome='ok' ORDER BY occurred_at"""),
                    args,
                ).all()
                assert sum(i.action == "submit" for i in ids) == 2
                report = {
                    "browser": browser.version,
                    "checked_at": datetime.now().astimezone().isoformat(),
                    "receipts": [i.receipt_no[:7] + "…" for i in receipts],
                    "requests": {i.action: str(i.request_id)[:8] + "…" for i in ids},
                    "parts": sent,
                }
                (ROOT / ".local/intake-poc.json").write_text(
                    json.dumps(report, ensure_ascii=False), encoding="utf8"
                )
        browser.close()
