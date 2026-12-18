from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from caseaxis.runtime import ROOT
from playwright.sync_api import sync_playwright

dist = ROOT / "apps/web/dist"
handler = partial(SimpleHTTPRequestHandler, directory=str(dist))
with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http, sync_playwright() as pw:
    Thread(target=http.serve_forever, daemon=True).start()
    origin = "http://127.0.0.1:" + str(http.server_port)
    browser = pw.chromium.launch(channel="chrome")
    page = browser.new_page()
    urls = []
    page.on("request", lambda req: urls.append(req.url))
    page.route(
        "**/*",
        lambda route: (
            route.continue_() if route.request.url.startswith(origin + "/") else route.abort()
        ),
    )
    page.goto(origin)
    page.get_by_role("button", name="重试").wait_for(timeout=8000)
    assert all(u.startswith(origin + "/") for u in urls)
    assert not any(s in page.locator("body").inner_text() for s in ["青禾", "模拟案件", "切换身份"])
    print("本地构建无外部请求，无 API 时进入故障页", len(urls))
    browser.close()
    http.shutdown()
