"""临时案件和合成引文，验证主办批量确认。"""

from contextlib import ExitStack

from caseaxis import fact_generation, ledger
from caseaxis.protocol import Problem
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_case_ui import account, button, click
from tests.test_intake_flow import data, headers
from tests.test_workflow_hints_browser import seed


def workspace(lead, root):
    return data(lead.client.post(
        root + "/search", headers=headers(lead), json={"view": "workspace"}
    ))


def command(view):
    return {
        "version": view["version"],
        "facts": [
            {"id": r["id"], "revision": r["revision"]}
            for r in view["records"] if view["fact_checks"].get(r["id"]) == ""
        ],
        "verify_uses": True, "reason": "核对合成原文及用途", "scope": "仅限材料记载",
    }


def test_confirm_all(kit, monkeypatch, runtime):
    lead, assistant, _, root, _, _ = kit
    seed(kit)
    monkeypatch.setattr(fact_generation.semantic_input, "related", lambda *a, **kw: ({}, None))
    data(lead.client.post(root + "/facts/generate", headers=headers(lead), json={}))
    path = root + "/facts/confirm-all"
    before = workspace(lead, root)
    body = command(before)
    assert len(body["facts"]) == 6

    def post(payload, who=lead):
        return who.client.post(path, headers=headers(who), json=payload)

    assert post(body, assistant).status_code in (403, 404)
    assert post(body | {"verify_uses": False}).status_code == 422
    assert post(body | {"version": "old"}).status_code == 412
    first = body["facts"][0]
    assert post(body | {"facts": [first, first]}).status_code == 422
    assert post(body | {"facts": [first | {"revision": 99}]}).status_code == 412
    assert post(body | {"reason": " "}).status_code == 400
    decide = ledger._decide

    def broken(op, row, decision):
        if row["id"] == body["facts"][1]["id"]:
            raise Problem(409, "STATE_CONFLICT")
        return decide(op, row, decision)

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "_decide", broken)
        assert post(body).status_code == 409
    assert workspace(lead, root)["version"] == before["version"]
    h = headers(lead)
    result = data(lead.client.post(path, headers=h, json=body))
    assert result["confirmed"] == 6
    assert data(lead.client.post(path, headers=h, json=body)) == result
    assert post(body).status_code == 412
    after = workspace(lead, root)
    assert command(after)["facts"] == []
    assert {r["id"] for r in after["records"] if r.get("premise")} == set(result["ids"])
    with runtime.db.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM fact_review")) == 6
        assert db.scalar(text("SELECT count(*) FROM case_audit WHERE action='org_confirm_facts' AND outcome='ok'")) == 1


def test_confirm_large_batch(kit, monkeypatch):
    lead, _, _, root, _, _ = kit
    refs, _ = seed(kit)
    groups = [
        {"method": "RULE", "question": f"问题 {i}", "statement": f"合成记载 {i}", "refs": [refs[i % 6]]}
        for i in range(378)
    ]
    monkeypatch.setattr(fact_generation, "analyze", lambda rows: groups)
    data(lead.client.post(root + "/facts/generate", headers=headers(lead), json={}))
    body = command(workspace(lead, root))
    assert len(body["facts"]) == 378
    result = data(lead.client.post(root + "/facts/confirm-all", headers=headers(lead), json=body))
    assert result["confirmed"] == 378 and len(set(result["ids"])) == 378
    view = workspace(lead, root)
    assert set(result["ids"]) <= {r["id"] for r in view["records"] if r.get("premise")}


def test_batch_preview_ui(kit, accounts, space):
    lead, _, case, root, _, _ = kit
    refs, _ = seed(kit)
    for idx in range(2):
        body = {"ref": refs[idx], "statement": f"合成事实{idx}", "question": f"核对记录{idx}"}
        data(lead.client.post(root + "/facts/manual", headers=headers(lead), json=body), 201)
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    with services(space[0], api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        page = account(stack, browser, url, {k: v.password for k, v in accounts.items()}, "lead")
        page.set_default_timeout(30000)
        page.goto(url + case.removeprefix("/api/v1") + "?tab=证据材料库")
        click(page, "事实账本")
        click(page, "一键确认全部事实")
        expect(button(page, "确认所选 2 条事实")).to_be_disabled()
        click(page, "取消批量确认")
        assert len(command(workspace(lead, root))["facts"]) == 2
        click(page, "一键确认全部事实")
        page.get_by_label("共同决定理由").fill("已核对原文")
        page.get_by_label("共同适用范围").fill("限记录本身")
        agree = page.get_by_label("我已核对所选事实", exact=False)
        agree.check()
        page.get_by_label("批量确认预览").get_by_role("checkbox").first.uncheck()
        expect(agree).not_to_be_checked()
        expect(button(page, "确认所选 1 条事实")).to_be_disabled()
        click(page, "全选可确认项")
        agree.check()
        click(page, "确认所选 2 条事实")
        expect(page.get_by_text("已保存，共确认 2 条事实", exact=False)).to_be_visible(timeout=30000)
        expect(button(page, "一键确认全部事实")).to_be_disabled()
        assert not command(workspace(lead, root))["facts"]
