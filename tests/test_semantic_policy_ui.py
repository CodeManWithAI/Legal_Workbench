"""临时库与 Chrome 联测。服务端始终本地，独立测试进程只接受合成回执。"""

from contextlib import ExitStack

from playwright.sync_api import expect

from database.migrate import migrate
from tests.test_case_ui import account, click, new_case


def test_semantic_limits_in_case(web, space):
    browser, url, users, _ = web
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    with ExitStack() as stack:
        page = account(stack, browser, url, users, "lead")
        new_case(page, "本案语义费用核对")
        click(page, "案件信息")
        enabled = page.get_by_label("允许本案新材料自动发送至 DeepSeek Flash")
        expect(enabled).not_to_be_checked()
        case = page.get_by_label("每案上限（元）")
        item = page.get_by_label("每件上限（元）")
        expect(case).to_have_value("10.00")
        expect(item).to_have_value("1.00")
        other = page.context.new_page()
        other.goto(page.url)
        expect(other.get_by_label("每案上限（元）")).to_have_value("10.00")
        case.fill("6.50")
        item.fill("0.30")
        with page.expect_response("**/semantic-policy") as write:
            click(page, "保存语义设置")
        assert write.value.status == 200 and not write.value.json()["data"]["enabled"]
        expect(page.get_by_text("已保存本案设置")).to_be_visible()
        other.get_by_label("每案上限（元）").fill("5.00")
        with other.expect_response("**/semantic-policy") as stale:
            click(other, "保存语义设置")
        assert stale.value.status == 412
        click(other, "重新读取")
        expect(other.get_by_label("每案上限（元）")).to_have_value("6.50")
        page.reload()
        expect(item).to_have_value("0.30")
        expect(enabled).not_to_be_checked()
        click(page, "成本与用量")
        section = page.locator("section").filter(has_text="本案语义辅助费用")
        expect(section).to_contain_text("每案上限 ¥6.50 · 每件上限 ¥0.30")
        expect(section).to_contain_text("已结算 ¥0")
        expect(section).to_contain_text("已预留 ¥0")


def test_synthetic_review_and_revoke(web, runtime, space, monkeypatch):
    from caseaxis import semantic_dispatch as dispatch
    from sqlalchemy import text

    from tests.support import Browser
    from tests.test_case_commands import data, headers, info
    from tests.test_case_ui import enroll_accounts
    from tests.test_parsing_ui import preview, send

    browser, url, users, admin = web
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    enroll_accounts(users, admin)
    sent = []

    def synthetic(command, packet, timeout, *, allow_hybrid=False):
        result = {"model": dispatch.policy.MODEL, "prompt": dispatch.policy.PROMPT}
        if packet["mode"] == "estimate":
            return {**result, "upper": "0.1"}
        assert allow_hybrid and packet["lines"] == ["我付了100元。"]
        sent.append(True)
        return {
            **result,
            "tariff": "off",
            "cost": "0.08",
            "usage": {"input_tokens": 20, "output_tokens": 2, "cached_tokens": 0},
            "items": [
                {
                    "id": 1,
                    "type": "已付陈述",
                    "subject": "我",
                    "action": "付了",
                    "amount": "100元",
                    "amounts": ["100元"],
                    "time": "",
                }
            ],
        }

    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "语义合成回执与撤权")
        case = "/api/v1" + p.url.split("?")[0][len(url) :]
        lead = Browser(runtime, users, "lead").sign_in()
        stack.callback(lead.logout)
        path = case + "/semantic-policy"
        assert not info(lead, path)["available"]
        body = {"enabled": True, "case_limit": "0.10", "item_limit": "0.10"}
        data(lead.client.put(path, json=body, headers=headers(lead, 0)))
        name = "语义联测.txt"
        send(p, [(name, "我付了100元。\n普通附记。".encode())])
        click(preview(p, name), "开始解析")
        expect(p.get_by_test_id("parsed-text")).to_be_visible(timeout=120000)
        panel = p.get_by_role("region", name="整理结果")
        expect(panel).to_contain_text("Flash 本次已结算 ¥0")
        with runtime.db.begin() as db:
            run = db.execute(
                text("SELECT * FROM ai_run WHERE case_id=:cid"),
                {"cid": case.rsplit("/", 1)[-1]},
            ).one()
            lease = db.scalar(
                text("""SELECT a.lease_id FROM work_attempt a
                JOIN work_unit w ON w.id=a.unit_id WHERE w.run_id=:r"""),
                {"r": run.id},
            )
            for account_row in dispatch.budget.billing.accounts(db, run):
                db.execute(
                    text("UPDATE budget_account SET ceiling=10 WHERE id=:id"),
                    {"id": account_row.id},
                )
        with monkeypatch.context() as env:
            env.setattr(dispatch.semantic_input, "gateway", synthetic)
            env.setattr(dispatch.semantic_input, "related", lambda _: ({}, None))
            env.setenv("CASEAXIS_EVIDENCE_CLOUD", "hybrid-l1")
            dispatch.completed(runtime, lease)
            dispatch.completed(runtime, lease)
        assert sent == [True]
        click(p, "刷新进度")
        expect(panel).to_contain_text("Flash 本次已结算 ¥0.080000")
        expect(panel).to_contain_text("本案额度占用已达 80%")
        panel.get_by_text("查看 Flash 未覆盖原文（1 处）").click()
        panel.get_by_role("button", name="普通附记。", exact=False).first.click()
        expect(p.get_by_test_id("parsed-text")).to_have_text("普通附记。")
        panel.get_by_text("查看语义建议（1 条）").click()
        note = panel.get_by_role("article", name="语义建议 1")
        expect(note).to_contain_text("100元")
        note.get_by_role("button", name="我付了100元。", exact=False).click()
        expect(p.get_by_test_id("parsed-text")).to_have_text("我付了100元。")
        note.get_by_label("拟证明事项（本次预览）").fill("待核合成流水")
        click(note, "本次忽略这条建议")
        click(panel, "恢复忽略的语义建议")
        expect(panel.get_by_text("查看语义建议（1 条）")).to_be_visible()
        data(
            lead.client.put(
                path, json=dict(body, enabled=False), headers=headers(lead, 1)
            )
        )
        click(p, "刷新进度")
        expect(panel).to_contain_text("本案自动分析已关闭")
        expect(panel.get_by_text("查看语义建议（1 条）")).to_have_count(0)
        expect(panel).to_contain_text("Flash 本次已结算 ¥0.080000")
        expect(panel.get_by_label("选择当前范围可纳入内容")).to_be_enabled()
