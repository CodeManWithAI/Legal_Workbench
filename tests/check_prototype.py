"""只在原型副本的静态构建上检查，拦截非本机资源。"""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from caseaxis.runtime import ROOT
from playwright.sync_api import expect, sync_playwright

dist = ROOT / ".local/prototype/dist"
handler = partial(SimpleHTTPRequestHandler, directory=str(dist))
with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http, sync_playwright() as pw:
    Thread(target=http.serve_forever, daemon=True).start()
    origin = "http://127.0.0.1:" + str(http.server_port)
    browser = pw.chromium.launch(channel="chrome")
    page = browser.new_page(viewport={"width": 1400, "height": 860})
    page.set_default_timeout(5000)
    page.route(
        "**/*",
        lambda route: (
            route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
        ),
    )
    page.goto(origin)
    expect(page.get_by_role("heading", name="案件列表")).to_be_visible()
    rows = page.locator("tbody tr")
    assert rows.count() > 0
    first = rows.first.locator("button").first
    title = first.locator("span").first.inner_text()
    first.click()
    expect(page.get_by_text(title, exact=False).first).to_be_visible()
    page.get_by_role("button", name="案轴首页").click()
    expect(page.get_by_role("heading", name="案件列表")).to_be_visible()
    page.get_by_role("combobox", name="当前身份").select_option("1")
    expect(page.get_by_role("button", name="新建案件")).to_have_count(0)
    page.get_by_role("combobox", name="当前身份").select_option("0")
    page.get_by_role("button", name="新建案件").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    print("原型副本通过列表、案件入口、返回、切换身份、新建弹窗")
    browser.close()
    http.shutdown()
