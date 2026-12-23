from contextlib import ExitStack

import pytest
from caseaxis import agent_flow, agent_graph
from playwright.sync_api import expect
from sqlalchemy import text

from database.migrate import migrate
from tests.support import Browser
from tests.test_agent_flow import drain
from tests.test_case_commands import data, info
from tests.test_case_team import post
from tests.test_case_ui import account, button, click, enroll_accounts, new_case


@pytest.fixture(scope="module")
def agent_web(request, space):
    pytest.importorskip("langgraph.checkpoint.postgres")
    with pytest.MonkeyPatch.context() as env:
        env.setenv("CASEAXIS_AI_FIXTURES", "1")
        env.setenv("CASEAXIS_AGENT_LAB", "1")
        migrate(space[0], "v15_agents")
        agent_graph.initialize(space[0])
        yield request.getfixturevalue("web")


def test_run(agent_web, runtime):
    browser, url, users, admin = agent_web
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "合成六路初查")
        case = "/api/v1" + p.url.split("?")[0][len(url) :]
        calls = []
        p.on("request", lambda r: calls.append(r.url))
        click(p, "智能体演练")
        click(p, "智能体运行")
        expect(p.get_by_text("今借到人民币 500000 元。")).to_be_visible()
        for action in ("批准专项核查", "跳过专项"):
            if action == "跳过专项":
                click(p, "查看演练计划")
            click(p, "确认并启动初查")
            expect(button(p, "取消本次运行")).to_be_visible(timeout=15000)
            with runtime.db.begin() as db:
                # 等后台解析轮询归还共享调度锁，再在同一事务内断言槽数。
                db.execute(text("SELECT pg_advisory_xact_lock(501809)"))
                drain(db, 6)
            expect(button(p, action)).to_be_visible(timeout=12500)
            if action == "批准专项核查":
                selected = p.get_by_label("运行历史").input_value()
                p.context.set_offline(True)
                expect(p.get_by_text("连接中断", exact=True)).to_be_visible()
                expect(button(p, action)).to_have_count(0)
                p.context.set_offline(False)
                expect(p.get_by_label("运行历史")).to_have_value(
                    selected, timeout=15000
                )
                expect(button(p, action)).to_be_visible()
            p.reload()
            expect(button(p, action)).to_be_visible(timeout=12000)
            with p.expect_response("**/decision"):
                click(p, action)
            with runtime.db.begin() as db:
                db.execute(text("SELECT pg_advisory_xact_lock(501809)"))
                agent_flow.recover(db)
                if action == "批准专项核查":
                    drain(db, 2)
            expect(button(p, "采纳").first).to_be_visible(timeout=12000)
            card = p.get_by_role("article").first
            card.locator("summary").click()
            expect(card.get_by_text("今借到人民币 500000 元。")).to_be_visible()
            button(p, "采纳").first.click()
            expect(p.get_by_text("已采纳 ·", exact=False)).to_be_visible()
            expect(
                p.get_by_role(
                    "heading",
                    name="已批准专项" if action == "批准专项核查" else "已跳过专项",
                )
            ).to_be_visible()
            expect(p.get_by_role("article")).to_have_count(
                8 if action == "批准专项核查" else 6
            )
            expect(
                p.get_by_text("独立演练 · 合成材料 · 模拟判断与额度")
            ).to_be_visible()
            card.get_by_role("combobox").select_option("需要补证")
            if action == "跳过专项":
                # 第一次请求在浏览器侧中断。回查后必须由律师手动重试。
                p.route("**/review", lambda route: route.abort(), times=1)
            click(card, "退回")
            if action == "跳过专项":
                expect(button(p, "重试原操作")).to_be_visible()
                expect(card.get_by_text("已采纳 ·", exact=False)).to_be_visible()
                click(p, "重试原操作")
            expect(card.get_by_text("已退回 · 需要补证", exact=False)).to_be_visible()
            expect(button(p, "批准专项核查")).to_have_count(0)
            p.set_viewport_size({"width": 375, "height": 800})
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            p.set_viewport_size({"width": 1400, "height": 910})
        assert not any("/legal/" in url for url in calls)
        with runtime.db.connect() as db:
            assert (
                db.scalar(
                    text("SELECT count(*) FROM agent_flow WHERE batch_id IS NOT NULL")
                )
                == 1
            )
        click(p, "查看演练计划")
        click(p, "确认并启动初查")
        click(p, "取消本次运行")
        click(p, "确认取消，不再恢复")
        expect(p.get_by_role("heading", name="已取消", exact=True)).to_be_visible()
        expect(button(p, "重新核对额度并恢复")).to_have_count(0)
        expect(button(p, "取消本次运行")).to_have_count(0)
        leader = Browser(runtime, users, "lead").sign_in()
        successor = Browser(runtime, users, "successor").sign_in()
        stack.callback(leader.logout)
        stack.callback(successor.logout)
        post(
            leader,
            case + "/handover",
            {
                "new_lead_id": data(successor.session())["membership_id"],
                "reason": "合成交接",
            },
            info(leader, case)["revision"],
            "handover",
        )
        expect(p.get_by_text("已停止订阅", exact=True)).to_be_visible(timeout=15000)
        expect(p.get_by_label("运行历史")).to_have_count(0)
        expect(p.get_by_role("article")).to_have_count(0)
        other = account(stack, browser, url, users, "observer")
        other.goto(p.url)
        expect(button(other, "确认并启动初查")).to_have_count(0)


def test_late_progress_switch_and_logout(agent_web):
    """真实进度流上补送乱序事件，回查时重放本案更早的真实快照。"""
    browser, url, users, _ = agent_web
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        page.evaluate("""() => {
            window.feeds = [];
            window.EventSource = class extends EventSource {
                constructor(...args) {
                    super(...args);
                    if (this.url.includes('/ai-runs/')) feeds.push(this);
                }
            };
            window.replay = (feed, id, seq, type='progress') => {
                const data = JSON.stringify({run_id:id, revision:seq, state:'RUNNING'});
                feed.dispatchEvent(new MessageEvent(type,{data,lastEventId:String(seq)}));
            };
        }""")
        new_case(page, "进度乱序合成甲案")
        writes = []
        page.on(
            "request",
            lambda req: (
                writes.append(req.url)
                if req.method == "POST"
                and ("agent-runs" in req.url or "ai-runs" in req.url)
                else None
            ),
        )
        click(page, "智能体演练")
        click(page, "智能体运行")
        with page.expect_response("**/agent-runs/*") as initial:
            click(page, "确认并启动初查")
        early = initial.value.json()
        old = early["data"]["run"]
        endpoint = initial.value.url
        expect(page.get_by_text("进度已连接", exact=True)).to_be_visible(timeout=15000)
        page.evaluate("() => { window.firstFeed = feeds.at(-1) }")
        click(page, "取消本次运行")
        with page.expect_response(endpoint) as latest:
            click(page, "确认取消，不再恢复")
        current = latest.value.json()["data"]["run"]
        assert current["id"] == old["id"] and current["revision"] > old["revision"]
        stopped = page.get_by_role("heading", name="已取消", exact=True)
        expect(stopped).to_be_visible()
        # 旧帧、重复帧不触发写操作，跳号后必须回查；迟到的旧快照也不能恢复取消按钮。
        page.route(endpoint, lambda route: route.fulfill(json=early), times=1)
        with page.expect_response(endpoint) as stale:
            page.evaluate(
                """({id, revision}) => {
                    for (const seq of [revision,revision-1,revision,revision+3])
                        replay(firstFeed,id,seq);
                }""",
                {"id": old["id"], "revision": current["revision"]},
            )
        assert stale.value.json()["data"]["run"]["revision"] == old["revision"]
        expect(stopped).to_be_visible()
        with page.expect_response(endpoint, timeout=8000) as refreshed:
            page.evaluate("id => replay(firstFeed,id,1,'reset')", old["id"])
        assert refreshed.value.json()["data"]["run"]["state"] == "CANCELLED"
        expect(stopped).to_be_visible()
        expect(button(page, "取消本次运行")).to_have_count(0)

        click(page, "我的案件")
        new_case(page, "进度切换合成乙案")
        click(page, "智能体演练")
        click(page, "智能体运行")
        expect(button(page, "确认并启动初查")).to_be_enabled()
        assert page.evaluate("firstFeed.readyState === EventSource.CLOSED")
        expect(page.get_by_label("运行历史")).to_have_count(0)
        click(page, "确认并启动初查")
        expect(page.get_by_text("进度已连接", exact=True)).to_be_visible(timeout=15000)
        selected = page.get_by_label("运行历史")
        second = selected.input_value()
        assert second != old["id"]
        page.evaluate(
            """id => {
            replay(firstFeed,id,999);
            replay(firstFeed,id,999,'access-ended');
            replay(feeds.at(-1),id,999);
        }""",
            old["id"],
        )
        expect(selected).to_have_value(second)
        expect(stopped).to_have_count(0)
        expect(button(page, "取消本次运行")).to_be_enabled()
        expect(page.get_by_text("进度乱序合成甲案", exact=True)).to_have_count(0)

        click(page, "退出登录")
        expect(page.get_by_role("heading", name="登录案轴")).to_be_visible()
        assert page.evaluate("feeds.every(f => f.readyState === EventSource.CLOSED)")
        page.evaluate("id => replay(feeds.at(-1),id,1000,'reset')", second)
        expect(selected).to_have_count(0)
        expect(page.get_by_role("article")).to_have_count(0)
        expect(page.get_by_text("进度切换合成乙案", exact=True)).to_have_count(0)
        expect(page.get_by_text("独立演练", exact=False)).to_have_count(0)
        # 只允许两案各启动一次、甲案取消一次，任何事件都不能触发重派。
        assert [u.rsplit("/", 1)[-1] for u in writes] == [
            "agent-runs",
            "cancel",
            "agent-runs",
        ]
