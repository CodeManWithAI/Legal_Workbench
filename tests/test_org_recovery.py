"""在真实 Chrome 中模拟标注成功但回执丢失、旧页延迟及切换身份。"""

from contextlib import ExitStack

from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_browser import sign_in
from tests.test_case_ui import account, click


def test_lost_response_and_switch(kit, accounts, space):
    name, admin = space
    _, _, case, _, _, _ = kit
    users = {k: v.password for k, v in accounts.items()}
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    target = url + case.removeprefix("/api/v1") + "?tab=证据材料库"
    with services(name, api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        p = account(stack, browser, url, users, "lead")
        p.goto(target)
        click(p, "原始文件")
        p.get_by_role("button").filter(has_text="聊天上.png").click()
        expect(p.locator("canvas")).to_be_visible(timeout=20000)
        quote = "甲说投资款，待核对"
        p.get_by_label("原文摘录").fill(quote)
        # 由 Chrome 完成实际 HTTPS 请求，仅在浏览器收到成功响应后模拟断线。
        p.evaluate("""() => {
          const send=window.fetch.bind(window);
          window.lastSave=0;
          window.fetch=async(...args)=>{
            const result=await send(...args);
            if (result.url.endsWith('/units') && result.ok && !window.lastSave) {
              window.lastSave=result.status;
              throw new TypeError('Connection lost after annotation');
            }
            if (result.url.endsWith('/organization/search') && window.delaySearch) {
              window.delaySearch=false;
              await new Promise(done=>{window.resumeSearch=done});
            }
            return result;
          };
        }""")
        click(p, "保存标注")
        expect(p.locator("canvas")).to_have_count(0)
        click(p, "重新载入")
        assert p.evaluate("window.lastSave") == 201
        p.get_by_label("检索本案材料").fill("投资款")
        expect(p.get_by_text("原始文件 · 1", exact=True)).to_be_visible()
        p.get_by_role("button").filter(has_text="聊天上.png").click()
        expect(p.get_by_text(quote, exact=True)).to_be_visible()
        expect(p.get_by_role("region", name="原件详情")).to_be_visible()
        with admin.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM content_unit_version")) == 1
        second = p.context.new_page()
        second.goto(url + "/cases")
        expect(second.get_by_role("heading", name="我的案件")).to_be_visible()
        p.evaluate("window.delaySearch=true")
        # 保持详情打开，使用键盘触发列表刷新，验证切换身份会清除旧预览。
        p.get_by_role("button", name="刷新", exact=True).press("Enter")
        p.wait_for_function("typeof window.resumeSearch==='function'")
        expect(p.locator("canvas")).to_be_visible()
        click(second, "退出登录")
        expect(p.get_by_role("heading", name="登录案轴")).to_be_visible()
        sign_in(second, users, "observer")
        expect(p.get_by_text("暂无可访问案件")).to_be_visible()
        p.evaluate("window.resumeSearch()")
        expect(p.locator("canvas")).to_have_count(0)
        expect(p.get_by_label("检索本案材料")).to_have_count(0)
        assert quote not in p.locator("body").inner_text()
        p.goto(target)
        expect(p.get_by_text("案件不存在或不可见")).to_be_visible()
        assert "聊天上.png" not in p.locator("body").inner_text()
