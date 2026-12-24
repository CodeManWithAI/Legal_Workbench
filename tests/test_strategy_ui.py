"""合成材料、合成论证回执和真实 Chrome。无需外部模型。"""

import os
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from caseaxis import argument_scope
from playwright.sync_api import expect

from database.migrate import migrate
from tests.support import Browser
from tests.test_argument_amounts import ROUTE
from tests.test_arguments_ui import matrix
from tests.test_case_commands import data, info
from tests.test_case_team import add, post
from tests.test_case_ui import account, button, click
from tests.test_evidence_graph_ui import case_with_sources
from tests.test_legal_citations import LAW
from tests.test_strategy import decided


def test_strategy_ui(request, space, runtime, monkeypatch):
    for flag in ("ARGUMENTS", "ARGUMENT_STANDARD", "STRATEGIES"):
        monkeypatch.setenv("CASEAXIS_" + flag, "1")
    monkeypatch.setattr(argument_scope, "local_route", lambda: ROUTE)
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v20_strategy")
    web = request.getfixturevalue("web")
    browser, url, users, _ = web
    with ExitStack() as stack:
        page, lead, case = case_with_sources(stack, web, runtime)
        helper = Browser(runtime, users, "assistant").sign_in()
        stack.callback(helper.logout)
        add(lead, case, "assistant", helper)
        matrix(lead, case)
        row = info(lead, case + "/organization/reasoning")["rows"][0]
        req = {
            "mode": "standard",
            "side": "respondent",
            "opponent": "合成请求方",
            "issue": row["issue"],
            "cutoff": datetime.now(UTC).isoformat(),
            "as_of": LAW["as_of"],
            "rows": [{"id": row["id"], "revision": row["revision"]}],
            "excluded": [],
            "actual_statements": [],
            "amount_cap": "0.000000",
            "max_rounds": 1,
        }
        target = decided(lead, case, runtime, monkeypatch, req)
        calls = []
        page.on(
            "request", lambda r: calls.append(r.url) if r.method == "POST" else None
        )
        page.reload()
        for label in (
            "法律研究",
            "要件矩阵",
            "进入法律论证",
            "查看运行",
            "比较诉讼策略",
            "拟定策略",
        ):
            click(page, label)

        def fill(label, value):
            page.get_by_label(label, exact=True).last.fill(value)

        for label, value in [
            ("委托人", "模拟甲"),
            ("委托目标", "核清第三方付款的归属"),
            ("期限与硬约束", "十日内核实"),
        ]:
            fill(label, value)
        page.get_by_label("已与委托人确认目标和约束").check()
        for i, title in enumerate(("主方案", "备选方案 1")):
            if i:
                click(page, "添加备选方案")
            for label, value in [
                (
                    "法律与事实前提",
                    "第三方付款对应本案" if not i else "对应关系尚未确认",
                ),
                ("未决风险", "仍需核对收款主体"),
                ("行动顺序", "核对付款指示" if not i else "先补证"),
                ("责任人", "主办"),
                ("转向条件", "无法取得书面指示时"),
                ("最不利情形下的准备", "保留争议并核实流水"),
            ]:
                fill(label, value)
            page.get_by_label(title + " E01 证明方向", exact=True).select_option(
                "support"
            )
            page.get_by_label(title + " E02 证明方向", exact=True).select_option(
                "counter"
            )
        click(page, "预览策略比较")
        table = page.get_by_role("table", name="策略逐项对照")
        expect(table).to_contain_text("未知 / 未知")
        expect(table.get_by_text("备选方案 1", exact=True)).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        click(page, "备选方案 1")
        expect(table.get_by_text("先补证", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        table.get_by_role("button", name="E02").last.click()
        expect(page.locator("#source-E02")).to_be_focused()
        button(page, "定位原件").last.click()
        expect(page.get_by_text("第 2 / 3 页", exact=True)).to_be_visible()
        click(page, "返回法律论证")
        expect(table.get_by_text("先补证", exact=True)).to_be_visible()
        page.set_viewport_size({"width": 1400, "height": 910})
        fill("版本说明", "复核第三方付款依据")
        page.get_by_label("已逐项核对事实前提", exact=False).check()
        # 仍由浏览器向隔离服务发送原请求。服务确认成功后仅丢掉这一次响应。
        page.evaluate("""() => {
            const original = window.fetch
            window.fetch = async (...args) => {
                const result = await original(...args)
                if (result.url.endsWith('/strategy/versions') && result.status === 201) {
                    window.fetch = original
                    throw new TypeError('模拟回执丢失')
                }
                return result
            }
        }""")
        click(page, "保存策略版本")
        expect(page.get_by_text("暂未收到回执", exact=False)).to_be_visible()
        click(page, "保存策略版本")
        expect(page.get_by_text("策略版本已保存", exact=False)).to_be_visible()
        assert len(info(lead, target)["versions"]) == 1
        page.get_by_label("办理路径").select_option(index=1)
        fill("决定理由", "先核对付款指示")
        click(page, "选定方案")
        expect(page.get_by_text("已记录主办决定 · 选定", exact=True)).to_be_visible()
        page.get_by_label("办理路径").select_option(index=1)
        page.get_by_label("已核收件").select_option(index=1)
        fill("决定理由", "关联第三方付款回单")
        click(page, "关联补证并标记复核")
        expect(table.get_by_text("需要复核", exact=True)).to_have_count(1)
        if os.getenv("CASEAXIS_STRATEGY_PREVIEW"):
            page.locator("section").filter(has=table).last.scroll_into_view_if_needed()
            page.screenshot(
                path=Path(os.environ["CASEAXIS_STRATEGY_PREVIEW"]), full_page=True
            )
        click(page, "转入标准复查")
        expect(button(page, "确认进入论证准备")).to_be_visible()
        click(page, "确认进入论证准备")
        expect(page.get_by_label("复查历史运行")).to_have_value(target.split("/")[-2])
        assert not any(x.endswith(("/runs", "/plans")) for x in calls)
        click(page, "查看运行")
        click(page, "比较诉讼策略")
        expect(table).to_be_visible()
        other = account(stack, browser, url, users, "assistant")
        other.goto(page.url)
        expect(button(other, "案件概览")).to_be_visible(timeout=15000)
        expect(other.get_by_text("核清第三方付款的归属", exact=False)).to_have_count(0)
        successor = Browser(runtime, users, "successor").sign_in()
        stack.callback(successor.logout)
        post(
            lead,
            case + "/handover",
            {
                "new_lead_id": data(successor.session())["membership_id"],
                "reason": "模拟交接",
            },
            info(lead, case)["revision"],
            "handover",
        )
        click(page, "刷新论证")
        expect(table).to_have_count(0)
        expect(page.get_by_text("核清第三方付款的归属", exact=False)).to_have_count(0)
