"""V0.8-1 使用隔离库、合成材料、真实 Chrome，不启动任何生成。"""

import os
import tempfile
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from caseaxis import argument_scope
from playwright.sync_api import expect

from database.migrate import migrate
from tests.support import Browser
from tests.test_argument_amounts import ROUTE
from tests.test_argument_standard import execute
from tests.test_case_commands import data, info
from tests.test_case_team import add, post
from tests.test_case_ui import account, button, click
from tests.test_evidence_graph_ui import case_with_sources
from tests.test_legal_citations import LAW, save
from tests.test_reasoning import draft
from tests.test_reasoning_ui import confirmed_fact


def matrix(lead, case):
    citation = save(lead, case, LAW)
    confirmed_fact(lead, case)
    path = case + "/organization/reasoning"
    board = info(lead, path)
    units = sorted(board["sources"], key=lambda s: s["page"])
    payload = draft(
        board,
        issue="借款是否足额交付",
        element="借款实际交付金额",
        burden="本案举证责任仍须核对",
        gap="尚需核对五万元差额",
        support_ids=[units[0]["id"]],
        counter_ids=[units[1]["id"]],
        citation_ids=[citation["id"]],
        fact_ids=[board["facts"][0]["id"]],
    )
    row = post(lead, path, payload, None)
    post(
        lead,
        path + "/" + row["id"] + "/decision",
        {"version": board["version"], "decision": "confirm", "reason": "保留差额"},
        1,
    )
    return citation


def screenshot(page, tag):
    if os.environ.get("CASEAXIS_ARGUMENT_PREVIEW") == "1":
        page.screenshot(
            path=Path(tempfile.gettempdir()) / f"caseaxis-argument-{tag}.png",
            full_page=True,
        )


def standard(page, lead, case, runtime, monkeypatch, admin):
    """使用当前隔离案件和合成回执执行五步，再以真实浏览器检查审查及转办。"""
    monkeypatch.setattr(argument_scope, "local_route", lambda: ROUTE)
    row = info(lead, case + "/organization/reasoning")["rows"][0]
    body = {
        "mode": "standard",
        "side": "respondent",
        "issue": row["issue"],
        "opponent": "合成请求方",
        "cutoff": datetime.now(UTC).isoformat(),
        "as_of": LAW["as_of"],
        "rows": [{"id": row["id"], "revision": row["revision"]}],
        "excluded": [],
        "actual_statements": [],
        "amount_cap": "0.000000",
        "max_rounds": 1,
    }
    path = case + "/organization/arguments"
    report, _ = execute(lead, runtime, monkeypatch, path, body, "normal")
    assert report["review_current"]
    click(page, "刷新论证")
    click(page, "查看运行")
    expect(page.get_by_role("region", name="待核差额")).to_contain_text("50,000 元")
    expect(page.get_by_text("C19 · 模拟质疑", exact=True)).to_be_visible()
    expect(page.get_by_text("当前范围未见经核实的对方陈述。")).to_be_visible()
    expect(
        page.get_by_role("paragraph").filter(has_text="缺少收款凭证，尚待核实。")
    ).to_be_visible()
    screenshot(page, "debate")
    click(page, "中立审查")
    preread = page.locator("article").filter(has_text="C20 · 独立预读")
    expect(preread).to_have_count(1)
    expect(preread).to_contain_text("差额50000.00元待核。")
    for alias in ("E01", "E02"):
        preread.get_by_role("button", name=alias, exact=True).click()
        expect(page.locator("#source-" + alias)).to_be_focused()
    expect(preread).not_to_contain_text("L01")
    expect(preread).not_to_contain_text("F01")
    for label, title in [
        ("要件矩阵", "借款实际交付金额"),
        ("事实账本", "借条记载金额是多少"),
        ("法律引用", "公开引用"),
    ]:
        with page.context.expect_page() as popup:
            page.get_by_role("link", name="新窗口核对" + label).click()
        target = popup.value
        try:
            expect(target.get_by_role("heading", name=title, exact=True)).to_be_visible(
                timeout=20000
            )
            if label == "法律引用":
                expect(target.locator("#linked-citation")).to_contain_text("模拟规范")
            if label == "事实账本":
                expect(target.get_by_text("事实详情", exact=True)).to_be_visible()
        finally:
            target.close()
        page.bring_to_front()
        expect(page.get_by_text("七项审查 · 已查 7 / 7")).to_be_visible(timeout=15000)
    page.reload()
    expect(page.get_by_text("七项审查 · 已查 7 / 7")).to_be_visible(timeout=15000)
    expect(page.get_by_text("七项审查 · 已查 7 / 7")).to_be_visible()
    page.get_by_text("证据充分性", exact=True).click()
    expect(page.get_by_text("缺少收款确认", exact=False)).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    button(page, "定位原件").first.click()
    expect(page.get_by_text("第 1 / 3 页", exact=True)).to_be_visible()
    click(page, "返回法律论证")
    expect(page.get_by_text("缺少收款确认", exact=False)).to_be_visible()
    screenshot(page, "review")
    click(page, "主办决定")
    screenshot(page, "decision")
    page.get_by_text("转办问题", exact=True).click()
    for kind in ("verify_fact", "verify_law", "revise", "supplement"):
        page.get_by_label("转办类别").select_option(kind)
        expect(page.get_by_label("转办目标")).to_be_visible()
    page.get_by_label("任务负责人").select_option(index=1)
    page.get_by_label("补证说明").fill("补充收款确认")
    page.get_by_label("转办理由").fill("收款证明待核")
    click(page, "预览转办")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    click(page, "确认转办")
    expect(page.get_by_text("已转办 · 补证", exact=False)).to_be_visible()
    page.get_by_text("处理单项意见", exact=True).click()
    page.get_by_role("combobox", name="单项处置", exact=True).select_option("reserve")
    page.get_by_label("处置范围").fill("当前收款凭证")
    page.get_by_label("处置理由").fill("材料待补")
    click(page, "记录单项处置")
    expect(page.get_by_text("已记录单项处置。", exact=True)).to_be_visible()
    expect(page.get_by_role("heading").filter(has_text="材料待补")).to_be_visible()
    page.get_by_label("底稿决定").select_option("reserve")
    page.get_by_role("textbox", name="适用范围", exact=True).fill("仅供内部核查")
    page.get_by_label("决定理由").fill("已逐项核对，保留争议")
    page.get_by_label("剩余风险及条件").fill("付款凭证不足，待补齐")
    page.get_by_label("策略影响").fill("暂缓")
    click(page, "记录主办决定")
    expect(page.get_by_text("已记录主办决定。", exact=True)).to_be_visible()
    assert info(lead, path + "/runs/" + report["id"])["state"] == "RESERVED"
    click(page, "返回论证准备")
    page.set_viewport_size({"width": 1400, "height": 910})
    page.get_by_label("复查历史运行").select_option(report["id"])
    current = info(lead, case + "/organization/reasoning")["rows"][0]
    body["rows"][0]["revision"] = current["revision"]
    body["parent_run_id"] = report["id"]
    second, _ = execute(lead, runtime, monkeypatch, path, body, "normal")
    click(page, "刷新论证")
    expect(button(page, "查看运行")).to_have_count(2)
    button(page, "查看运行").first.click()
    expect(page.get_by_role("region", name="补证前后对照")).to_contain_text("本次")
    page.get_by_text("修订回应", exact=True).click()
    reply = page.get_by_role("article").filter(has_text="修订回应")
    reply.get_by_label("修订内容").fill("待补充转账记录后重新核查。")
    reply.get_by_label("修订理由").fill("明确缺口")
    click(reply, "保存修订")
    expect(page.get_by_text("已保存人工修订", exact=False)).to_be_visible()
    expect(page.get_by_text("历史意见 · 1", exact=True)).to_be_visible()
    click(page, "中立审查")
    expect(page.get_by_text("以下为旧版审查", exact=False)).to_be_visible()
    assert not info(lead, path + "/runs/" + second["id"])["review_current"]
    click(page, "返回论证准备")
    page.get_by_role("checkbox", name="启用有限交锋").check()
    body.pop("parent_run_id")
    body.update(mode="limited", max_rounds=2)
    report, _ = execute(lead, runtime, monkeypatch, path, body, "limited")
    assert report["round"] == 2
    click(page, "刷新论证")
    expect(button(page, "查看运行")).to_have_count(3)
    button(page, "查看运行").first.click()
    coverage = page.get_by_role("region", name="交锋覆盖情况")
    expect(coverage).to_contain_text("2 / 2")
    expect(coverage).to_contain_text("范围受限")
    expect(page.get_by_text("C19 · 第二轮模拟追问", exact=True)).to_be_visible()
    expect(page.get_by_text("C18 · 第二轮回应", exact=True)).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    screenshot(page, "limited")
    hearing(page, lead, path, report, admin, runtime, monkeypatch)
    click(page, "法律研究")
    click(page, "法律论证")
    expect(button(page, "刷新论证")).to_be_visible()
    page.set_viewport_size({"width": 1400, "height": 910})


def hearing(page, lead, path, report, admin, runtime, monkeypatch):
    """演练专用的两条请求送到同一隔离库的主办测试客户端，消费端只用合成模型。"""
    from caseaxis import argument_worker

    from tests.test_argument_practice import grant
    from tests.test_case_commands import headers

    grant(admin, report["id"], monkeypatch)
    url = path + "/runs/" + report["id"]

    def service(route):
        req = route.request
        if req.method == "POST":
            response = lead.client.post(
                url + "/practice",
                json=req.post_data_json,
                headers=headers(
                    lead, report["revision"], req.headers["idempotency-key"]
                ),
            )
            assert response.status_code == 201, (
                response.status_code,
                req.post_data_json["action"],
                response.json().get("error", {}).get("code"),
            )
            if response.status_code == 201:
                for _ in range(2):
                    if not argument_worker.tick(runtime):
                        break
        else:
            response = lead.client.get(url)
        route.fulfill(status=response.status_code, json=response.json())

    pattern = "**" + url + "*"
    page.route(pattern, service)
    page.route("**" + url + "/practice", service)
    try:
        click(page, "刷新论证")
        page.get_by_text("互动模拟开庭 · 独立演练", exact=True).click()
        page.get_by_label("演练陈述").fill("本次陈述仅核对交付关系。")
        page.get_by_label("演练证明目的").fill("核实借条记载。")
        page.get_by_role("checkbox", name="E01", exact=False).first.check()
        page.get_by_label("提问上限").select_option("2")
        page.get_by_role("checkbox", name="确认沿用本次范围", exact=False).check()
        with page.expect_response("**" + url + "/practice") as ack:
            click(page, "开始本场演练")
        assert ack.value.status == 201
        state = info(lead, url)["practice"]["items"]
        if state:
            assert state[0]["state"] == "WAITING_USER", (
                state[0]["state"],
                state[0]["reason"],
                state[0]["calls"],
            )
        expect(page.get_by_text("请说明证明目的。", exact=True)).to_be_visible(
            timeout=12000
        )
        click(page, "暂停演练")
        click(page, "恢复演练")
        page.get_by_label("本轮回答").fill("请明确需核对的凭据。")
        click(page, "要求澄清")
        click(page, "确认本机追问")
        expect(page.get_by_text("如何核对原件？", exact=True)).to_be_visible()
        page.get_by_label("本轮回答").fill("现有回单的对应关系待核。")
        click(page, "暂缓回答")
        expect(page.get_by_text("现有回单的对应关系待核。", exact=True)).to_be_visible()
        click(page, "结束并独立复盘")
        expect(page.get_by_label("复盘异议")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        screenshot(page, "practice")
        page.set_viewport_size({"width": 1400, "height": 910})
        page.get_by_label("复盘异议").fill("核对原件后再判断。")
        click(page, "记录异议")
        expect(page.get_by_text("核对原件后再判断。", exact=True)).to_be_visible()
        expect(button(page, "开始本场演练")).to_be_disabled()
        page.get_by_label("演练陈述").fill("重新核对交付凭证。")
        page.get_by_role("checkbox", name="E01", exact=False).first.check()
        page.get_by_label("提问上限").select_option("1")
        page.get_by_role("checkbox", name="确认沿用本次范围", exact=False).check()
        click(page, "开始本场演练")
        expect(page.get_by_text("两场对照 · 仅供复盘", exact=True)).to_be_visible(
            timeout=18000
        )
        click(page, "结束本场，不复盘")
        expect(page.get_by_text("已结束，未复盘", exact=True)).to_be_visible()
        assert len(info(lead, url)["practice"]["items"]) == 2
        click(page, "模拟法庭")
        click(page, "模拟开庭")
        page.get_by_label("开庭陈述", exact=True).fill("自主练习不传给模型")
        click(page, "选择论证记录")
        button(page, "查看演练范围").first.click()
        expect(page.get_by_text("已结束，未复盘", exact=True)).to_be_visible()
        expect(page.get_by_label("演练陈述")).to_have_value("")
        expect(page.get_by_text("依据索引 · ", exact=False)).to_be_visible()
        expect(button(page, "开始本场演练")).to_be_disabled()
        assert len(info(lead, url)["practice"]["items"]) == 2
    finally:
        page.unroute(pattern, service)
        page.unroute("**" + url + "/practice", service)


def test_arguments_ui(request, space, runtime, monkeypatch):
    monkeypatch.setenv("CASEAXIS_ARGUMENTS", "1")
    monkeypatch.setenv("CASEAXIS_ARGUMENT_STANDARD", "1")
    monkeypatch.setenv("CASEAXIS_ARGUMENT_LIMITED", "1")
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v18_reasoning")
    web = request.getfixturevalue("web")
    browser, url, users, _ = web
    with ExitStack() as stack:
        page, lead, case = case_with_sources(stack, web, runtime)
        helper = Browser(runtime, users, "assistant").sign_in()
        stack.callback(helper.logout)
        add(lead, case, "assistant", helper)
        citation = matrix(lead, case)
        calls = []
        page.on(
            "request", lambda r: calls.append(r.url) if "/arguments/" in r.url else None
        )
        page.reload()
        click(page, "法律研究")
        click(page, "要件矩阵")
        expect(button(page, "修订要件")).to_be_visible()
        expect(button(page, "法律论证")).to_have_count(0)
        expect(button(page, "进入法律论证")).to_have_count(0)
        assert not calls
        migrate(space[0], "v19_argument_review")
        page.reload()
        click(page, "进入法律论证")
        expect(button(page, "核对论证范围")).to_be_disabled()
        page.get_by_label("我方代理立场").select_option("respondent")
        page.get_by_label("相对方", exact=True).fill("合成原告")
        page.get_by_label("法律适用时点").fill("2021-06-01")
        click(page, "核对论证范围")
        note = "合同与回单记载存在差异，实际交付仍须核查。"
        page.get_by_label("人工起稿").fill(note)
        differences = page.get_by_role("region", name="待核差额")
        expect(differences).to_contain_text("50,000 元")
        expect(differences).to_contain_text("M01 · 待核")
        for alias in ("E01", "E02"):
            differences.get_by_role("button", name="核对 " + alias).click()
            expect(page.locator("#source-" + alias)).to_be_focused()
        expect(page.get_by_text("我方为被请求方", exact=False)).to_be_visible()
        expect(page.get_by_role("link", name="核对官方原文")).to_have_attribute(
            "href", LAW["url"]
        )
        screenshot(page, "desk")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        screenshot(page, "mobile")
        button(page, "定位原件").last.click()
        expect(page.get_by_text("第 2 / 3 页", exact=True)).to_be_visible()
        click(page, "返回法律论证")
        expect(page.get_by_label("人工起稿")).to_have_value(note)
        expect(button(page, "定位原件").last).to_be_focused()
        click(page, "保存人工草稿")
        expect(page.get_by_text("已保存人工草稿", exact=False)).to_be_visible()
        page.reload()
        page.get_by_text("人工草稿", exact=True).click()
        expect(page.get_by_text(note, exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1400, "height": 910})
        click(page, "返回要件矩阵")
        click(page, "法律论证")
        expect(button(page, "核对论证范围")).to_be_disabled()
        page.route("**/arguments/options", lambda route: route.abort())
        click(page, "刷新论证")
        expect(page.get_by_text("暂时无法读取论证工作台", exact=False)).to_be_visible()
        expect(page.get_by_text(note, exact=True)).to_have_count(0)
        page.unroute("**/arguments/options")
        click(page, "重新载入")
        page.get_by_text("人工草稿", exact=True).click()
        expect(page.get_by_text(note, exact=True)).to_be_visible()
        other = account(stack, browser, url, users, "assistant")
        other.goto(page.url)
        expect(button(other, "案件概览")).to_be_visible(timeout=15000)
        expect(button(other, "法律论证")).to_have_count(0)
        expect(other.get_by_text(note, exact=True)).to_have_count(0)
        standard(page, lead, case, runtime, monkeypatch, space[1])
        save(lead, case, LAW | {"version": "模拟新版本", "previous_id": citation["id"]})
        click(page, "刷新论证")
        expect(page.get_by_text("人工草稿 · 需复核", exact=True)).to_be_visible()
        expect(page.get_by_text(note, exact=True)).to_have_count(0)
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
        expect(page.get_by_text("人工草稿 · 需复核", exact=True)).to_have_count(0)
        expect(button(page, "刷新论证")).to_have_count(0)
        assert calls and not any(u.endswith("/runs") for u in calls)
