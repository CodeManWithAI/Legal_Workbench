"""EW-F。合成材料、隔离库与真实桌面 Chrome，覆盖建议到人工决定的两条独立路径。"""

from contextlib import ExitStack

from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_case_ui import account, button, click
from tests.test_intake_flow import info, post
from tests.test_org_access import grant
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_library import make_unit, review


def seed(kit):
    lead, _, _, root, _, items = kit
    samples = [
        (0, 1, "借款人张某，我下周还款。"),
        (0, 2, "交易编号A100，付款人张某，2026年9月1日支付50万元。"),
        (1, 1, "交易编号A100，付款人张某，2026年9月1日支付45万元。"),
        (2, 1, "交易编号B200，付款人李某，2026年9月1日支付60万元。"),
        (1, 1, "我还没转。"),
        (2, 1, "赵某转述：借款人张某，我下周还款。"),
    ]
    groups = []
    for n, page, quote in samples:
        key = items[n]
        uid = make_unit(lead, root, key, page, quote=quote)
        review(lead, root, key, uid)
        groups.append([uid])
    entries = approve(lead, root, submit_draft(lead, root, groups))["entries"]
    refs = [
        info(lead, root + "/entries/" + eid)["record"]["parts"][0]["id"]
        for eid in entries
    ]
    return refs, entries


def test_from_entry_to_independent_checks(kit, accounts, space):
    name, admin = space
    lead, _, c, root, paths, _ = kit
    refs, entries = seed(kit)
    api, port = free_port(), free_port()
    url = f"https://127.0.0.1:{port}"
    link = url + c.removeprefix("/api/v1") + "?tab=证据材料库"
    users = {k: v.password for k, v in accounts.items()}

    def count(table):
        with admin.connect() as db:
            return db.scalar(text(f"SELECT COUNT(*) FROM {table}"))

    with services(name, api, port), sync_playwright() as pw, ExitStack() as stack:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        p = account(stack, browser, url, users, "lead")
        errors = []
        p.on("pageerror", lambda error: errors.append(error.name))
        p.goto(link)
        expect(p.get_by_text("正式条目 · 6")).to_be_visible(timeout=30000)
        click(p, "展开全部原文")
        first = p.get_by_text("借款人张某，我下周还款。", exact=True).locator("..")
        click(first, "用本段建立命题")
        form = p.locator("form").filter(has=button(p, "保存命题"))
        expect(form.locator("[name=ref]")).to_have_value(refs[0])
        expect(form.locator("[name=question]")).to_have_value("是否曾作出付款承诺？")
        expect(form.locator("[name=event]")).to_have_value("下周")
        expect(form.locator("[name=subject]")).to_have_value("张某")
        expect(form.locator("[name=direction]")).to_have_value("正向")
        expect(form.locator("[name=lawyer]")).not_to_be_checked()
        click(form, "忽略建议，手动填写")
        expect(form.locator("[name=question]")).to_have_value("")
        click(form, "重新带入建议")
        expect(form.locator("[name=question]")).to_have_value("是否曾作出付款承诺？")
        form.get_by_role("button").filter(has_text="合卷.pdf").click()
        expect(p.locator("canvas")).to_be_visible(timeout=30000)
        click(p, "返回事实账本")
        assert count("proposition") == count("fact_version") == 0
        form.locator("[name=question]").fill("甲是否承诺付款，是否已有履行凭证？")
        click(form, "保存命题")
        expect(p.get_by_text("＋ 补充正反依据")).to_be_visible()
        expect(p.get_by_text("正向 · 待核实", exact=True)).to_be_visible()
        assert count("proposition") == 1

        for n in (1, 2, 3, 4, 5):
            p.locator("summary").filter(has_text="补充正反依据").click()
            extra = p.locator("form").filter(has=button(p, "添加依据"))
            extra.locator("[name=ref]").select_option(refs[n])
            if n == 4:
                expect(extra.locator("[name=direction]")).to_have_value("反向")
            if n == 5:
                expect(extra.locator("[name=direction]")).to_have_value("待核")
            click(extra, "添加依据")
            expect(button(p, "定位原文 ↗")).to_have_count(n + 1)
        assert count("fact_version") == 0
        assert count("origin_group_version") == count("manual_issue") == 0
        click(p, "冲突核查")
        click(p, "AI 一键冲突核查")
        expect(p.get_by_text("条待复核建议", exact=False)).to_be_visible(timeout=240000)
        assert count("manual_issue") == 0
        money = p.get_by_role("article", name="金额建议")
        expect(money).to_have_count(1)
        expect(money).to_contain_text("金额相差 50,000 元")
        expect(money).not_to_contain_text("60万元")
        click(money, "本次忽略")
        expect(money).to_have_count(0)
        click(p, "来源分组")
        expect(p.get_by_text("材料来源 · 0", exact=True)).to_be_visible()
        expect(p.get_by_text("信息来源 · 0", exact=True)).to_be_visible()
        expect(p.get_by_role("article", name="材料来源建议").first).to_be_visible()
        click(p, "冲突核查")
        expect(money).to_have_count(0)
        click(p, "恢复本次忽略的建议（1）")
        money.get_by_role("button").filter(has_text="50万元").click()
        expect(p.get_by_text("第 2 / 3 页", exact=True)).to_be_visible(timeout=30000)
        click(p, "返回冲突核查")
        click(money, "带入问题表单")
        issue = p.locator("form").filter(has=button(p, "登记问题"))
        expect(issue.locator("[name=uses]:checked")).to_have_count(2)
        assert count("manual_issue") == 0
        issue.locator("[name=question]").fill("请比对同笔 A100 的回单与原始凭证")
        click(issue, "登记问题")
        expect(p.get_by_text("待核查", exact=True)).to_be_visible()
        expect(money).to_have_count(0)
        assert count("manual_issue") == 1
        click(p, "来源分组")
        suggestion = p.get_by_role("article", name="信息来源建议").filter(
            has_text="赵某转述"
        )
        expect(suggestion).to_have_count(1)
        suggestion.get_by_role("button").filter(has_text="赵某转述").click()
        expect(p.locator("canvas")).to_be_visible(timeout=30000)
        click(p, "返回来源分组")
        click(suggestion, "带入分组表单")
        group = p.locator("form").filter(has=button(p, "提交分组建议"))
        expect(group.locator("[name=uses]:checked")).to_have_count(2)
        expect(group.locator("[name=dimension]")).to_have_value("INFORMATION")
        expect(group.locator("[name=relation]")).to_have_value("转述")
        group.get_by_placeholder("分组依据").fill("需核对最初来源")
        click(group, "提交分组建议")
        saved = p.get_by_role("article").filter(has_text="信息来源 · 待核实")
        expect(saved).to_be_visible()
        expect(p.get_by_text("信息来源 · 0", exact=True)).to_be_visible()
        expect(suggestion).to_have_count(0)
        saved.locator("summary").filter(has_text="审核来源组").click()
        saved.locator("[name=decision]").select_option("驳回")
        saved.get_by_placeholder("分组依据").fill("缺少足以认定转述的原件")
        click(saved, "提交分组决定")
        expect(p.get_by_text("信息来源 · 驳回", exact=True)).to_be_visible()
        expect(suggestion).to_have_count(0)
        p.reload()
        click(p, "来源分组")
        expect(suggestion).to_have_count(0)
        expect(p.get_by_text("信息来源 · 驳回", exact=True)).to_be_visible()
        p.locator("summary").filter(has_text="分组历史").first.click()
        expect(
            p.locator("details[open]").filter(has_text="分组历史").first
        ).to_contain_text("需核对最初来源")
        expect(p.get_by_text("信息来源 · 0", exact=True)).to_be_visible()
        click(p, "冲突核查")
        expect(money).to_have_count(0)
        assert count("fact_version") == 0
        assert count("origin_group_version") == 2
        assert count("manual_issue") == 1

        # 助理只有原件读取权时，不能看到待核依据的自动建议和计数。
        assistant = info(lead, paths[0].split("/items/")[0])["uploader_id"]
        read = grant(lead, c, assistant, "read_original")
        a = account(stack, browser, url, users, "assistant")
        a.goto(link)
        click(a, "来源分组")
        expect(a.get_by_role("article", name="材料来源建议")).to_have_count(0)
        expect(button(a, "带入分组表单")).to_have_count(0)
        grant(lead, c, assistant, "edit_split")
        a.reload()
        click(a, "来源分组")
        expect(a.get_by_role("article", name="材料来源建议").first).to_be_visible()
        expect(button(a, "提交分组决定")).to_have_count(0)
        post(
            lead,
            c + "/grants/" + read["id"] + "/revoke",
            {"reason": "收回"},
            1,
            "revoke",
            read["id"],
        )
        a.reload()
        expect(a.get_by_text("金额相差", exact=False)).to_have_count(0)
        click(a, "证据管理")
        expect(button(a, "原始材料")).to_have_count(0)
        old = info(lead, root + "/entries/" + entries[2])["record"]
        post(
            lead,
            root + "/entries/" + entries[2] + "/withdrawals",
            {"reason": "旧版本不再适用"},
            old["revision"],
        )
        p.reload()
        click(p, "冲突核查")
        expect(money).to_have_count(0)
        expect(p.get_by_text("重新核查", exact=True).first).to_be_visible()
        assert count("manual_issue") == 1
        assert not errors
