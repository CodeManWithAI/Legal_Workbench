"""通过真实 Chrome、HTTPS 和 Vite 代理验收隔离任务提示，不调用模型。"""

from contextlib import ExitStack

import pytest
from playwright.sync_api import expect
from sqlalchemy import text

from tests.test_ai_web_api import advance, isolated_run, replenish
from tests.test_browser import sign_in
from tests.test_case_ui import account, button, click, new_case


@pytest.fixture(scope="module")
def ai_web(request):
    with pytest.MonkeyPatch.context() as env:
        env.setenv("CASEAXIS_AI_FIXTURES", "1")
        yield request.getfixturevalue("web")


def logout(page):
    click(page, "退出登录")
    expect(page.get_by_role("heading", name="登录案轴")).to_be_visible()


def test_progress_through_proxy(ai_web):
    browser, url, users, admin = ai_web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        requests = []
        p.on("request", lambda r: requests.append((r.method, r.url)))
        with p.expect_response("**/ai-runs") as initial:
            new_case(p, "无任务与断线回查")
        assert initial.value.json()["data"] == {"items": [], "total": 0}
        section = p.get_by_role("heading", name="任务进度")
        expect(section).to_have_count(0)
        expect(p.get_by_text("AI 运行检查")).to_have_count(0)
        case = p.url.split("/cases/")[1].split("?")[0]
        run_id = isolated_run(admin, "/cases/" + case)
        endpoint = url + "/api/v1/cases/" + case + "/ai-runs/" + run_id
        with p.expect_response(endpoint + "/events", timeout=15000) as stream:
            p.reload()
        assert stream.value.headers["content-type"].startswith("text/event-stream")
        expect(p.get_by_text("已完成 0 / 6 项", exact=False)).to_be_visible()
        expect(p.get_by_text("测试任务", exact=False)).to_be_visible()
        advance(admin, run_id, revision=2, completed=2)
        expect(p.get_by_text("已完成 2 / 6 项", exact=False)).to_be_visible(
            timeout=9500
        )
        assert all(target != endpoint for _, target in requests)
        # 丢掉中间的第 3 号进度，页面需重新获取快照。
        with p.expect_response(endpoint, timeout=12000):
            advance(
                admin, run_id, revision=4, completed=5, state="BLOCKED", reason="BUDGET"
            )
        expect(p.get_by_text("剩余额度不足", exact=False)).to_be_visible(timeout=9500)
        expect(p.get_by_text("已完成 5 / 6 项，还有 1 项未完成")).to_be_visible()
        expect(button(p, "继续处理")).to_be_visible()
        body = p.locator("body").inner_text()
        assert not any(
            word in body
            for word in ["RabbitMQ", "BGE", "模型网关", "BUDGET", "BLOCKED"]
        )
        p.set_viewport_size({"width": 375, "height": 760})
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        p.set_viewport_size({"width": 1400, "height": 910})
        with p.expect_response(endpoint + "/events", timeout=15000):
            p.reload()
        expect(p.get_by_text("剩余额度不足", exact=False)).to_be_visible()
        advance(
            admin, run_id, revision=5, completed=5, failed=1, state="PARTIAL_SUCCESS"
        )
        expect(p.get_by_text("部分完成", exact=True)).to_be_visible(timeout=9500)
        expect(button(p, "继续处理")).to_have_count(0)
        expect(button(p, "取消任务")).to_have_count(0)
        with admin.begin() as db:
            db.execute(
                text("UPDATE ai_run SET active=false WHERE id=:id"), {"id": run_id}
            )
        expect(section).to_have_count(0, timeout=9500)
        expect(p.get_by_role("heading", name="无任务与断线回查")).to_be_visible(
            timeout=9500
        )
        expect(p.get_by_text(run_id, exact=False)).to_have_count(0)
        assert all(method == "GET" for method, target in requests if "/ai-" in target)
        logout(p)


def test_switch_task_renews_access(ai_web):
    browser, url, users, admin = ai_web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "核对多项任务")
        case = "/cases/" + p.url.split("/cases/")[1].split("?")[0]
        first = isolated_run(admin, case)
        second = isolated_run(admin, case)
        p.reload()
        field = p.get_by_role("combobox", name="选择任务")
        expect(field).to_have_value(second)
        advance(admin, first, revision=2, completed=4)
        field.select_option(first)
        expect(p.get_by_text("已完成 4 / 6 项", exact=False)).to_be_visible()
        with admin.begin() as db:
            db.execute(
                text("UPDATE ai_run SET active=false WHERE id=:id"), {"id": second}
            )
        field.select_option(second)
        expect(field).to_have_count(0)
        expect(p.get_by_text("已完成 4 / 6 项", exact=False)).to_be_visible()
        expect(p.get_by_text(second, exact=False)).to_have_count(0)
        link = p.url
        logout(p)
        sign_in(p, users, "observer")
        p.goto(link)
        expect(p.get_by_text("案件不存在或不可见")).to_be_visible()
        expect(p.get_by_text(first, exact=False)).to_have_count(0)


def test_resume_cancel_and_refresh(ai_web):
    browser, url, users, admin = ai_web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "暂停与恢复")
        case_id = p.url.split("/cases/")[1].split("?")[0]
        base = url + "/api/v1/cases/" + case_id + "/ai-runs"
        # 独立验收入口使用在任主办会话，页面本身没有提交操作。
        status, run_id = p.evaluate(
            """async base => {
              const session = await (await fetch('/api/v1/auth/session')).json()
              const res = await fetch(base, {method:'POST',
                headers:{'Content-Type':'application/json', 'X-CSRF-Token':session.data.csrf_token,
                         'Idempotency-Key':crypto.randomUUID()},
                body:JSON.stringify({sample:'blocked', version:1})})
              return [res.status,(await res.json()).data?.run_id]
            }""",
            base,
        )
        assert status == 202
        p.reload()
        expect(p.get_by_text("剩余额度不足", exact=False)).to_be_visible(timeout=10000)
        click(p, "成本与用量")
        expect(p.get_by_text("本案当前任期内的任务费用")).to_be_visible()
        click(p, "打开案件")
        click(p, "继续处理")
        expect(p.get_by_role("alert")).to_contain_text("额度仍然不足")
        replenish(admin, run_id)
        click(p, "继续处理")
        expect(p.get_by_text("排队中", exact=True)).to_be_visible()
        # 仅丢弃已生效的取消回执。页面应核对快照，不能重发控制。
        p.evaluate("""() => {
            const raw=window.fetch
            window.cancels=[]
            window.fetch=async (...args)=>{
                const response=await raw(...args)
                if(String(args[0]).endsWith('/cancel')) {
                    window.cancels.push(response.status)
                    throw new TypeError('lost receipt')
                }
                return response
            }
        }""")
        click(p, "取消任务")
        click(p, "确认取消任务")
        expect(p.get_by_text("已取消", exact=True)).to_be_visible()
        assert p.evaluate("window.cancels") == [200]
        p.reload()
        expect(p.get_by_text("已取消", exact=True)).to_be_visible()
        expect(button(p, "继续处理")).to_have_count(0)
        assert (
            p.evaluate(
                "async base => (await (await fetch(base)).json()).data.total", base
            )
            == 1
        )
        logout(p)


def test_disconnect_recovers_without_replay(ai_web):
    browser, url, users, admin = ai_web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "断线后重新查看")
        case = p.url.split("/cases/")[1].split("?")[0]
        run_id = isolated_run(admin, "/cases/" + case)
        endpoint = url + "/api/v1/cases/" + case + "/ai-runs/" + run_id
        posts = []
        p.on(
            "request",
            lambda r: (
                posts.append(r.url) if "/ai-" in r.url and r.method == "POST" else None
            ),
        )
        # 捕获真实 EventSource，在重连后补送旧序号，不能用它们覆盖已确认的进度。
        p.add_init_script("""window.EventSource = class extends EventSource {
           constructor(...args) {super(...args); window.currentFeed=this}
        }""")
        p.route(endpoint + "/events", lambda route: route.abort(), times=1)
        p.route(endpoint, lambda route: route.abort(), times=1)
        p.reload()
        expect(p.get_by_text("连接暂时中断", exact=False)).to_be_visible(timeout=15000)
        expect(button(p, "取消任务")).to_be_disabled()
        with p.expect_response(endpoint + "/events", timeout=16000):
            advance(admin, run_id, revision=2, completed=3)
        progress = p.get_by_role("status").filter(has_text="已完成")
        expect(progress).to_contain_text("3 / 6")
        p.evaluate(
            """id => {
           for (const revision of [1,2]) {
             const data=JSON.stringify({run_id:id,revision,state:'RUNNING',completed:0,total:6,
               actions:[],created_at:'2026-12-21T09:30:00+08:00'})
             currentFeed.dispatchEvent(new MessageEvent('progress',{data,lastEventId:String(revision)}))
           }
        }""",
            run_id,
        )
        expect(progress).to_contain_text("3 / 6")
        expect(button(p, "取消任务")).to_be_enabled()
        assert posts == []
        # 会话失效后，服务端心跳前复查，页面立即收起原内容。
        with admin.begin() as db:
            db.execute(
                text("""UPDATE account SET session_epoch=session_epoch+1
                WHERE login_key='lead'""")
            )
        expect(p.get_by_role("textbox", name="账号", exact=True)).to_be_editable(
            timeout=10000
        )
        expect(p.get_by_text(run_id, exact=False)).to_have_count(0)
