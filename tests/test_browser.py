import socket
from uuid import uuid4

import pytest
from caseaxis.runtime import ROOT
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.support import prepare, reset
from tests.test_cases import extra


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def web(space, runtime, request):
    if not request.config.getoption("--live"):
        pytest.skip("通过 verify 显式运行真实浏览器")
    name, admin = space
    users = prepare(runtime, admin)
    api, port = free_port(), free_port()
    with services(name, api, port), sync_playwright() as pw:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        yield browser, "https://127.0.0.1:" + str(port), users, admin
        browser.close()


def sign_in(page, users, key="lead", wrong=False):
    expect(page.get_by_text("动态验证", exact=False)).to_have_count(0)
    page.get_by_role("textbox", name="账号", exact=True).fill(key)
    page.locator("#password").fill(uuid4().hex if wrong else users[key])
    with page.expect_response("**/api/v1/auth/login") as response:
        page.get_by_role("button", name="登录", exact=True).click()
    if wrong:
        expect(page.get_by_role("alert")).to_contain_text("账号或密码错误")
    else:
        expect(page.get_by_role("heading", name="我的案件")).to_be_visible(timeout=12000)
    return response.value.json()["request_id"]


def shot(page, name):
    page.screenshot(path=ROOT / ".local" / (name + ".png"), full_page=True)


def test_login(web):
    browser, url, users, admin = web
    reset(admin)
    with browser.new_context(viewport={"width": 1360, "height": 840}) as context:
        p = context.new_page()
        p.set_default_timeout(10000)
        p.goto(url + "/cases/" + str(uuid4()))
        expect(p.get_by_role("heading", name="登录案轴")).to_be_visible()
        shot(p, "login")
        wrong = sign_in(p, users, wrong=True)
        assert "/login" in p.url
        verified = sign_in(p, users)
        assert p.url == url + "/cases"
        cookie = context.cookies()[0]
        assert cookie["httpOnly"] and cookie["secure"] and cookie["sameSite"] == "Lax"
        shot(p, "list")
        p.get_by_role("button", name="青禾", exact=False).click()
        expect(p.get_by_text("案件概览")).to_be_visible()
        expect(p.get_by_text("待确认")).to_have_count(2)
        link = p.url
        p.reload()
        expect(p.get_by_text("案件概览")).to_be_visible()
        shot(p, "detail")
        with p.expect_response("**/auth/logout") as response:
            p.get_by_role("button", name="退出登录").click()
        signed_out = response.value.json()["request_id"]
        expect(p.get_by_role("heading", name="登录案轴")).to_be_visible()
        p.go_back()
        expect(p.get_by_role("heading", name="登录案轴")).to_be_visible()
        p.goto(link)
        expect(p.get_by_role("heading", name="登录案轴")).to_be_visible()
        other = sign_in(p, users, "observer")
        expect(p.get_by_text("暂无可访问案件")).to_be_visible()
        p.goto(link)
        expect(p.get_by_text("案件不存在或不可见")).to_be_visible()
        assert "青禾" not in p.locator("body").inner_text()
        with admin.connect() as db:
            for rid, event, verdict in [
                (wrong, "login", "deny"),
                (verified, "login", "ok"),
                (signed_out, "logout", "ok"),
                (other, "login", "ok"),
            ]:
                row = db.execute(
                    text("SELECT event,result FROM identity_audit WHERE request_id=:rid"),
                    dict(rid=rid),
                ).one()
                assert tuple(row) == (event, verdict)
                print("审计核对", rid, event, verdict)


def test_retry(web):
    browser, url, users, admin = web
    reset(admin)
    with browser.new_context(viewport={"width": 390, "height": 844}) as context:
        page = context.new_page()
        page.goto(url)
        sign_in(page, users)
        page.route(
            "**/api/v1/cases?*",
            lambda route: route.fulfill(
                status=503,
                json={
                    "request_id": str(uuid4()),
                    "error": {
                        "message": "服务暂不可用",
                        "code": "SERVICE_UNAVAILABLE",
                        "retryable": True,
                    },
                },
            ),
        )
        page.get_by_role("button", name="查询").click()
        expect(page.get_by_text("服务暂不可用")).to_be_visible()
        assert "青禾" not in page.locator("body").inner_text()
        page.unroute("**/api/v1/cases?*")
        with page.expect_response("**/auth/session"):
            page.get_by_role("button", name="重试").click()
        expect(page.get_by_text("YH-2026-001")).to_be_visible()
        shot(page, "mobile")


def test_tabs(web):
    browser, url, users, admin = web
    reset(admin)
    with browser.new_context() as context:
        a = context.new_page()
        a.goto(url)
        sign_in(a, users)
        b = context.new_page()
        with b.expect_response("**/api/v1/cases*") as original:
            b.goto(url + "/cases")
        expect(b.get_by_text("YH-2026-001")).to_be_visible()
        b.get_by_label("搜索案件").fill("青禾")
        delayed = []
        payload = original.value.json()
        assert "青禾" in str(payload)

        def delay(route):
            delayed.append(route)

        b.route("**/cases?*q=*", delay, times=1)
        b.get_by_role("button", name="查询").click()
        for _ in range(100):
            if delayed:
                break
            b.wait_for_timeout(50)
        assert delayed
        a.get_by_role("button", name="退出登录").click()
        expect(b.get_by_role("heading", name="登录案轴")).to_be_visible()
        sign_in(a, users, "observer")
        expect(b.get_by_text("暂无可访问案件")).to_be_visible()
        delayed[0].fulfill(status=200, json=payload)
        expect(b.get_by_label("搜索案件")).to_have_value("")
        assert "青禾" not in b.locator("body").inner_text()
        b.reload()
        expect(b.get_by_text("暂无可访问案件")).to_be_visible()


def test_expired_case(web):
    browser, url, users, admin = web
    reset(admin)
    with admin.begin() as db:
        other = extra(db)
    with browser.new_context() as context:
        page = context.new_page()
        page.goto(url)
        sign_in(page, users)
        page.get_by_role("button", name="青禾", exact=False).click()
        expect(page.get_by_text("案件概览")).to_be_visible()
        with admin.begin() as db:
            db.execute(
                text("UPDATE case_member SET active=false WHERE case_id<>:id"), dict(id=other)
            )
        page.reload()
        expect(page.get_by_text("案件不存在或不可见")).to_be_visible()
        page.get_by_text("← 返回我的案件").click()
        page.get_by_role("button", name="第二宗模拟案件").click()
        expect(page.get_by_text("案件概览")).to_be_visible()
        assert "青禾" not in page.locator("body").inner_text()
