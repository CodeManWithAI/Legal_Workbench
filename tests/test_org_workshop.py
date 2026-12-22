"""真实 Chromium 会话回放事实、来源和冲突，重启后检查历史。"""

import json
from contextlib import ExitStack

from caseaxis.runtime import ROOT
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_case_ui import account, click
from tests.test_intake_flow import info, post
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_facts import propose
from tests.test_org_library import make_unit, review


def expand(p, label):
    p.locator("summary").filter(has_text=label).first.click()


def seed_workshop(kit):
    b, _a, _c, root, _paths, items = kit
    units = []
    for i, txt, page in zip(
        items,
        ["甲说已还款，实际付款待核", "甲：上个月转的。", "甲：我说过已还款。"],
        [3, 1, 1],
        strict=True,
    ):
        u = make_unit(b, root, i, page, quote=txt)
        review(b, root, i, u)
        units.append([u])
    entries = approve(b, root, submit_draft(b, root, units))["entries"]
    refs = [
        info(b, root + "/entries/" + et)["record"]["parts"][0]["id"] for et in entries
    ]
    prop = propose(b, root, refs[0], "甲是否曾作出还款陈述")
    post(
        b,
        root + "/propositions/" + prop["id"] + "/uses",
        {"ref": refs[2], "purpose": "是否转述", "direction": "反向", "lawyer": True},
        1,
    )
    return refs


def lawyer(p):
    click(p, "事实账本")
    p.get_by_role("button").filter(has_text="甲是否曾作出还款陈述").click()
    expand(p, "录入事实候选")
    p.get_by_placeholder("事实表述", exact=True).fill("甲说已经还款")
    click(p, "保存候选")
    for i in range(2):
        expand(p, "律师核验与修订")
        p.get_by_label("账本决定").select_option("律师确认")
        p.get_by_placeholder("决定理由").fill("仅核对陈述原文")
        p.get_by_placeholder("适用范围", exact=True).fill("原话")
        if i:
            p.locator("textarea[name=statement]:visible").fill(
                "甲曾声称已还款，实际情况待核"
            )
        click(p, "保存律师决定")
        if i:
            expect(
                p.locator("strong").filter(has_text="甲曾声称已还款，实际情况待核")
            ).to_be_visible()
        expect(p.get_by_text("工作前提", exact=True)).to_be_visible()
    expand(p, "事实修订历史")
    p.locator("details[open]").filter(has_text="事实修订历史").get_by_role(
        "button"
    ).filter(has_text="正向").first.click()
    expect(p.locator("canvas")).to_be_visible(timeout=20000)
    expect(p.get_by_text("第 3 / 3 页", exact=True)).to_be_visible()
    expect(p.get_by_text("关联命题 · 甲是否曾作出还款陈述", exact=True)).to_be_visible()
    click(p, "返回事实账本")
    click(p, "来源分组")


def groups(p):
    for pos, (dim, i) in enumerate(
        [("MATERIAL", 1), ("MATERIAL", 2), ("INFORMATION", 1)]
    ):
        expand(p, "提议来源分组")
        f = p.locator("form").filter(has=p.get_by_role("button", name="提交分组建议"))
        f.locator("[name=dimension]").select_option(dim)
        f.locator("[name=uses]").nth(i - 1).check()
        if dim == "INFORMATION":
            f.locator("[name=uses]").nth(1).check()
        f.locator("[name=origin_key]").select_option(index=i)
        f.get_by_placeholder("形成或转述路径").fill(
            "同源消息" if pos == 2 else "独立形成"
        )
        f.get_by_placeholder("分组依据").fill("核对原文")
        click(f, "提交分组建议")
        d = (
            p.get_by_role("article")
            .filter(has=p.locator("span:visible").filter(has_text="· 待核实"))
            .first
        )
        expand(d, "审核来源组")
        d.get_by_placeholder("分组依据").fill("据原文确认")
        d.get_by_label("来源明确", exact=False).check()
        click(d, "提交分组决定")
        expect(
            p.get_by_text("材料来源 · " + str(min(2, pos + 1)), exact=True)
        ).to_be_visible()
        expect(
            p.get_by_text("信息来源 · " + str(int(pos == 2)), exact=True)
        ).to_be_visible()
    p.screenshot(path=str(ROOT / ".local/org-origin.png"), full_page=True)
    click(p, "冲突核查")
    expand(p, "登记待核问题")
    p.get_by_placeholder("需要核对的问题").fill("需比对还款表述")
    p.get_by_label("冲突类型").select_option("陈述")
    click(p, "登记问题")
    expand(p, "律师核查处理")
    p.get_by_placeholder("解释、处理意见与依据").fill("待更多原件")
    click(p, "记录处理")
    expect(
        p.get_by_role("article").get_by_role("status").filter(has_text="核查中")
    ).to_be_visible()


def test_workshop(kit, accounts, space, runtime):
    name, admin = space
    b, _a, c, root, _paths, _items = kit
    refs = seed_workshop(kit)
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    users = {k: v.password for k, v in accounts.items()}

    def snapshot():
        with admin.connect() as db:
            return {
                table: db.scalar(
                    text(
                        f"SELECT md5(string_agg(to_jsonb(t)::text,',' ORDER BY id)) FROM {table} t"
                    )
                )
                for table in [
                    "account",
                    "case_file",
                    "case_grant",
                    "intake_item",
                    "file_version",
                    "evidence_ref",
                    "origin_group_version",
                    "fact_version",
                ]
            }

    with sync_playwright() as pw:
        for run in range(2):
            with services(name, api, port), ExitStack() as stack:
                wait_port(api)
                wait_port(port)
                browser = pw.chromium.launch(channel="chrome", headless=True)
                stack.callback(browser.close)
                probe = browser.new_page()
                res = probe.goto(url + "/api/v1/auth/bootstrap")
                assert res and res.status == 200 and res.json()["data"]["csrf_token"]
                probe.close()
                p = account(stack, browser, url, users, "lead")
                p.goto(url + c.removeprefix("/api/v1") + "?tab=证据材料库")
                if run == 0:
                    lawyer(p)
                    groups(p)
                    before = snapshot()
                else:
                    click(p, "来源分组")
                    expect(p.get_by_text("信息来源 · 1", exact=True)).to_be_visible()
                    click(p, "事实账本")
                    p.get_by_role("button").filter(has_text="甲是否曾作出还款陈述").click()
                    expect(p.get_by_text("工作前提", exact=True)).to_be_visible()
                    assert before == snapshot()
                    assert info(b, root + "/refs/" + refs[0])["part"]["page"] == 3
                    with admin.connect() as db:
                        logs = db.execute(
                            text(
                                "SELECT action,request_id FROM case_audit WHERE action LIKE 'org_%' AND outcome='ok' ORDER BY occurred_at"
                            )
                        ).all()
                        results = {
                            "browser": browser.version,
                            "tables": len(before),
                            "requests": {r.action: str(r.request_id)[:8] for r in logs},
                            "sha256": [
                                r.sha256
                                for r in db.execute(
                                    text("SELECT sha256 FROM file_version ORDER BY id")
                                )
                            ],
                        }
                        (ROOT / ".local/org-checks.json").write_text(
                            json.dumps(results), encoding="utf8"
                        )
                click(p, "退出登录")
                expect(p.get_by_role("heading", name="登录案轴")).to_be_visible()
