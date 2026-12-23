from contextlib import ExitStack, contextmanager

import pytest
from caseaxis import agent_graph
from playwright.sync_api import expect
from sqlalchemy import text

from database.migrate import migrate
from scripts.serve import services
from tests.conftest import free_port, isolated_space
from tests.support import prepare
from tests.test_case_ui import account, button, click, new_case


def test_daily_portal(request, space, monkeypatch):
    if not request.config.getoption("--live"):
        pytest.skip("需真实浏览器")
    pytest.importorskip("langgraph.checkpoint.postgres")
    api = free_port()
    monkeypatch.setenv("CASEAXIS_TEST_AGENT_PORT", str(api))
    migrate(space[0], "v14_legal")
    browser, url, users, daily = request.getfixturevalue("web")
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        page.set_default_timeout(20000)
        new_case(page, "日常模拟案")
        daily_id = page.url.split("?")[0].split("/")[-1]
        click(page, "智能体演练")
        click(page, "智能体运行")
        expect(button(page, "重试连接")).to_be_visible(timeout=20000)
        expect(button(page, "确认并启动初查")).to_have_count(0)
        lab, admin = stack.enter_context(contextmanager(isolated_space)())
        migrate(lab, "v15_agents")
        agent_graph.initialize(lab)
        credentials = prepare(None, admin)
        with monkeypatch.context() as env:
            env.setenv("CASEAXIS_AGENT_LAB", "1")
            env.setenv("CASEAXIS_AI_FIXTURES", "1")
            stack.enter_context(services(lab, api, free_port()))
        calls = []
        page.on("request", lambda req: calls.append(req.url))
        click(page, "重试连接")
        page.get_by_label("演练主办 lead 的独立密码").fill(credentials["lead"])
        click(page, "进入演练")
        expect(page.get_by_text("今借到人民币 500000 元。")).to_be_visible(timeout=20000)
        assert daily_id not in "".join(u for u in calls if "/agent-lab/" in u)
        with admin.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM agent_flow")) == 0
        click(page, "确认并启动初查")
        expect(button(page, "取消本次运行")).to_be_visible(timeout=20000)
        expect(page.get_by_text("进度已连接", exact=True)).to_be_visible(timeout=20000)
        page.reload()
        expect(button(page, "取消本次运行")).to_be_visible(timeout=20000)
        with admin.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM agent_flow")) == 1
        click(page, "退出演练")
        expect(page.get_by_label("演练主办 lead 的独立密码")).to_be_visible()
        click(page, "案件概览")
        expect(page.get_by_role("heading", name="日常模拟案")).to_be_visible()
        click(page, "智能体演练")
        click(page, "智能体运行")
        page.get_by_label("演练主办 lead 的独立密码").fill(credentials["lead"])
        click(page, "进入演练")
        expect(button(page, "取消本次运行")).to_be_visible(timeout=20000)
        with page.expect_response("**/agent-lab/api/v1/auth/logout") as logout:
            click(page, "退出登录")
        assert logout.value.ok
        expect(page.get_by_role("heading", name="登录案轴")).to_be_visible()
        with daily.connect() as conn:
            assert conn.scalar(text("SELECT to_regclass('public.agent_flow')")) is None
        other = account(stack, browser, url, users, "observer")
        other.goto(url + "/cases/" + daily_id + "?tab=智能体运行")
        expect(other.get_by_text("案件不存在或不可见", exact=True)).to_be_visible()
        expect(button(other, "进入演练")).to_have_count(0)
        expect(button(other, "确认并启动初查")).to_have_count(0)
