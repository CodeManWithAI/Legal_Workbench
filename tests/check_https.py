from caseaxis.runtime import CFG
from playwright.sync_api import sync_playwright

from scripts.serve import services, wait_port

if __name__ == "__main__":
    with services(), sync_playwright() as driver:
        wait_port(CFG["WEB_PORT"])
        wait_port(CFG["API_PORT"])
        browser = driver.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        root = "https://127.0.0.1:" + CFG["WEB_PORT"]
        assert page.goto(root).ok
        page.locator("h1").first.wait_for()
        res = page.goto(root + "/api/v1/auth/bootstrap")
        assert res.status == 200 and "application/json" in res.headers["content-type"]
        print("Chrome", browser.version, root, res.status, res.headers.get("server"))
        browser.close()
