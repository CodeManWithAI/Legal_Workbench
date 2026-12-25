"""全案核查只用合成材料，在独立测试库验证。"""

from contextlib import ExitStack

from caseaxis import case_conflicts as checks
from playwright.sync_api import expect, sync_playwright

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_batch_facts import command, workspace
from tests.test_case_ui import account, button, click
from tests.test_intake_flow import data, headers, info
from tests.test_org_access import grant
from tests.test_workflow_hints_browser import seed


def sample(i, text):
    return {"id": str(i), "amount": "", "subject": "", "event": "", "text": text, "refs": {i}}


def test_entire_scope(monkeypatch):
    rows = [sample(i, f"交易编号X{i:04d}，支付5元") for i in range(378)]
    rows[0] = sample(0, "交易编号A123，付款人张某，2026年9月1日已支付5万元")
    rows[-1] = sample(377, "交易编号A123，付款人王某，2026年9月2日尚未支付45000元")
    seen = []
    monkeypatch.setattr(checks.semantic_input, "mining_related",
                        lambda texts, groups, progress: (seen.extend(texts) or {}, None))
    progress = []
    scan = checks.compare(rows, lambda *args: progress.append(args))
    assert len(seen) == scan["count"] == 378 and scan["model"] is None
    assert scan["comparisons"] == 71253
    assert progress[0] == ("compare", 0, 378) and progress[-1] == ("verify", 71253, 71253)
    assert scan["pairs"] == [
        {"facts": ["0", "377"], "kinds": ["金额", "时间", "主体", "陈述"], "basis": "同一编号"}
    ]
    a = checks.features(sample(1, "交易编号C200，约定支付5万元"))
    b = checks.features(sample(2, "交易编号C200，实际支付50,000元"))
    assert checks.differences(a, b, False)[0] == ["履行情况"]
    assert checks.differences(a, {**b, "refs": {1}}, True)[0] == []
    assert not checks.differences(a, {**b, "tx": {"Z001"}}, True)[0]
    a = checks.features(sample(1, "双方没有分居"))
    b = checks.features(sample(2, "二人已经分居"))
    assert checks.differences(a, b, True)[0] == ["陈述"]
    a = checks.features(sample(1, "交易编号A100，现金支付。"))
    b = checks.features(sample(2, "交易编号A100，银行转账支付。"))
    assert checks.differences(a, b, False)[0] == ["事件经过"]


def prepare(kit):
    lead, _, _, root, _, _ = kit
    refs, _ = seed(kit)
    for i in [1, 2, 3]:
        payload = {"ref": refs[i], "statement": f"合成事实{i}", "question": f"交易记录{i}"}
        data(lead.client.post(root + "/facts/manual", headers=headers(lead), json=payload), 201)
    data(lead.client.post(root + "/facts/confirm-all", headers=headers(lead),
                          json=command(workspace(lead, root))))


def test_scan_and_decide(kit, monkeypatch):
    lead, assistant, _, root, _, _ = kit
    prepare(kit)
    before = workspace(lead, root)
    assert len(before["conflict_facts"]) == 3
    path = root + "/facts/check-conflicts"
    save = root + "/facts/conflict-decisions"
    payload = {"version": before["version"]}
    assert assistant.client.post(path, headers=headers(assistant), json=payload).status_code in (403, 404)
    assert lead.client.post(path, headers=headers(lead), json={"version": "old"}).status_code == 412
    monkeypatch.setattr(checks.semantic_input, "mining_related", lambda *a: ({}, None))
    initial = checks.eligible
    reads = 0

    def changed(op):
        nonlocal reads
        reads += 1
        rows = initial(op)
        if reads == 2:
            rows.popitem()
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(checks, "eligible", changed)
        assert lead.client.post(path, headers=headers(lead), json=payload).status_code == 412
        assert reads == 2
    result = data(lead.client.post(path, headers=headers(lead), json=payload))
    assert result["model"] is None and result["comparisons"] == 3
    assert len(result["pairs"]) == 1 and result["pairs"][0]["kinds"] == ["金额"]
    assert workspace(lead, root)["version"] == payload["version"]
    pair = result["pairs"][0]["facts"]
    body = {**payload, "facts": pair, "kinds": ["金额"], "decision": "仍存在争议",
            "reason": "合成金额差异", "scope": "核对原始流水"}
    assert assistant.client.post(save, headers=headers(assistant, 0), json=body).status_code in (403, 404)
    assert lead.client.post(save, headers=headers(lead, 1), json=body).status_code == 412
    h = headers(lead, 0)
    receipt = data(lead.client.post(save, headers=h, json=body))
    assert data(lead.client.post(save, headers=h, json=body)) == receipt
    assert lead.client.post(save, headers=headers(lead, 0), json=body).status_code == 412
    after = workspace(lead, root)
    assert before["conflict_facts"] == after["conflict_facts"]
    assert len([r for r in after["records"] if r.get("premise")]) == 3
    assert [r["case_pair"] for r in after["records"] if r.get("case_pair")] == [sorted(pair)]
    updated = {**body, "version": after["version"], "decision": "排除冲突"}
    assert data(lead.client.post(save, headers=headers(lead, 1), json=updated))["revision"] == 2
    assert lead.client.post(path, headers=headers(lead), json=payload).status_code == 412


def test_case_conflicts_ui(kit, accounts, space):
    lead, _, case, root, paths, _ = kit
    # 同模块的接口用例可能已登记过另一组线索。独立执行时单独准备材料。
    if not workspace(lead, root)["conflict_facts"]:
        prepare(kit)
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    link = url + case.removeprefix("/api/v1") + "?tab=证据材料库&view=冲突核查"
    users = {k: v.password for k, v in accounts.items()}
    with services(space[0], api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        page = account(stack, browser, url, users, "lead")
        errors = []
        page.on("pageerror", lambda err: errors.append(err.name))
        starts = []
        page.on("request", lambda req: starts.append(1) if req.url.endswith("/facts/check-conflicts") else None)
        page.goto(link)
        expect(button(page, "AI 一键冲突核查")).to_be_disabled(timeout=15000)
        click(page, "AI 一键全案冲突核查")
        expect(page.get_by_role("progressbar", name="全案冲突核查进度")).to_be_visible()
        task = page.locator("[data-scan-id]")
        expect(task).to_be_visible(timeout=15000)
        ident = task.get_attribute("data-scan-id")
        page.route("**/facts/conflict-status", lambda route: route.abort(), times=1)
        other = page.context.new_page()
        other.bring_to_front()
        page.bring_to_front()
        other.close()
        expect(page.get_by_text("正在自动重连", exact=False)).to_be_visible(timeout=15000)
        expect(page.get_by_text("正在自动重连", exact=False)).to_have_count(0, timeout=20000)
        expect(task).to_have_attribute("data-scan-id", ident)
        page.reload()
        expect(task).to_have_attribute("data-scan-id", ident, timeout=20000)
        expect(page.get_by_text("本次发现 1 条线索", exact=False)).to_be_visible(timeout=235000)
        page.reload()
        expect(task).to_have_attribute("data-scan-id", ident, timeout=20000)
        expect(page.get_by_text("本次发现 1 条线索", exact=False)).to_be_visible()
        assert len(starts) == 1
        pair = page.get_by_role("article", name="全案冲突线索")
        expect(pair).to_contain_text("50万元")
        expect(pair).to_contain_text("45万元")
        expect(pair).not_to_contain_text("60万元")
        page.get_by_label("筛选差异类型").select_option(label="主体")
        expect(pair).to_have_count(0)
        page.get_by_label("筛选差异类型").select_option(label="金额")
        for n in (1, 2):
            click(pair, f"定位事实 {n} 原文 ↗")
            expect(page.locator("canvas")).to_be_visible(timeout=30000)
            click(page, "返回冲突核查")
        pair.locator("summary").filter(has_text="处理意见").or_(
            pair.get_by_text("律师复核与处理", exact=True)
        ).click()
        pair.get_by_label("处理决定").select_option("已有解释")
        pair.get_by_label("处理理由").fill("核对分次付款")
        pair.get_by_label("适用范围").fill("仅限合成交易")
        click(pair, "保存处理意见")
        expect(pair.locator("span").filter(has_text="已有解释")).to_be_visible(timeout=15000)
        page.reload()
        expect(task).to_have_attribute("data-scan-id", ident, timeout=20000)
        pair.locator("summary").filter(has_text="处理历史").click()
        expect(pair).to_contain_text("核对分次付款")
        assistant = info(lead, paths[0].split("/items/")[0])["uploader_id"]
        grant(lead, case, assistant, "read_original")
        reader = account(stack, browser, url, users, "assistant")
        reader.goto(link)
        expect(reader.get_by_role("heading", name="待证命题")).to_be_visible(timeout=15000)
        expect(button(reader, "AI 一键全案冲突核查")).to_have_count(0)
        expect(reader.get_by_text("核对分次付款", exact=False)).to_have_count(0)
        assert not errors
