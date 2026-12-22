"""隔离库、真实 Chrome。禁用外部服务，赠分耗尽与查价展示使用合成响应。"""

from contextlib import ExitStack

import pytest
from playwright.sync_api import expect

from database.migrate import migrate
from tests.support import Browser
from tests.test_case_commands import data, info
from tests.test_case_team import add, post
from tests.test_case_ui import account, button, click, dialog, enroll_accounts, new_case


@pytest.fixture(scope="module", autouse=True)
def offline():
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("CASEAXIS_LEGAL_MCP", raising=False)
        yield


def test_legal_workspace(web, runtime, space):
    browser, url, users, admin = web
    name = space[0]
    assert name.startswith("caseaxis_test_")
    migrate(name, "v14_legal")
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "合成法律检索案")
        case = "/api/v1" + p.url.split("?")[0][len(url) :]
        calls = []
        p.on("request", lambda req: calls.append(req.url))
        click(p, "法律研究")
        with p.expect_response("**/legal/status") as status:
            click(p, "法律检索")
        expect(p.get_by_text("未配置", exact=True)).to_be_visible()
        expect(button(p, "核对账户积分")).to_have_count(0)
        expect(button(p, "核对检索单价")).to_have_count(0)
        configured = status.value.json()
        configured["data"].update(configured=True, state="积分受阻", reason="仅供演示")
        p.route("**/legal/status", lambda route: route.fulfill(json=configured))
        sample = {
            "data": {
                "rates": {"law": {"enabled": True, "points": 17}},
                "reason": "单价仅供参考",
            }
        }
        p.route("**/legal/prices", lambda route: route.fulfill(json=sample))
        p.reload()
        expect(button(p, "核对检索单价")).to_be_visible()
        assert not any(u.endswith("/legal/prices") for u in calls)
        with p.expect_request("**/legal/prices") as prices:
            click(p, "核对检索单价")
        assert prices.value.post_data_json == {}
        rates = p.get_by_role("region", name="本次查价")
        expect(rates).to_contain_text("17 分/次")
        expect(rates).to_contain_text("类案关键词检索 · 未核实")
        assert sum(u.endswith("/legal/prices") for u in calls) == 1
        p.unroute("**/legal/status")
        p.unroute("**/legal/prices")
        p.reload()
        expect(p.get_by_text("未配置", exact=True)).to_be_visible()
        expect(rates).to_have_count(0)
        expect(p.get_by_role("link", name="前往北大法宝官网")).to_have_attribute(
            "href", "https://www.pkulaw.com/"
        )
        expect(button(p, "预览发送内容")).to_be_disabled()
        p.get_by_label("仅含公开通用条件（L1）").check()
        click(p, "预览发送内容")
        panel = p.get_by_role("region", name="发送预览")
        expect(panel).to_contain_text("尚未发送")
        expect(button(panel, "确认发送")).to_be_disabled()
        expect(button(panel, "复制检索词")).to_be_visible()
        assert "民间借贷" in panel.get_by_label("检索词").input_value()
        with p.expect_response("**/legal/cancel") as cancel:
            p.get_by_label("适用地域").select_option("北京")
        assert cancel.value.ok
        expect(panel).to_have_count(0)
        p.get_by_label("检索类型").select_option("case")
        with p.expect_response("**/legal/preview") as preview:
            click(p, "预览发送内容")
        expect(panel).to_contain_text("北京")
        expect(button(p, "确认发送")).to_be_disabled()
        with p.expect_response("**/legal/cancel") as cancel:
            click(p, "取消预览")
        assert cancel.value.ok
        expect(panel).to_have_count(0)
        # 使用已取消的本地回执模拟赠分耗尽，仅测试展示与按钮状态。
        body = preview.value.json()
        body["data"].update(
            state="积分受阻",
            reason="本案赠分已耗尽",
            available=0,
            price=1,
            can_send=False,
        )
        p.route("**/legal/preview", lambda route: route.fulfill(json=body), times=1)
        click(p, "预览发送内容")
        expect(panel).to_contain_text("本案赠分已耗尽")
        expect(button(p, "确认发送")).to_be_disabled()
        p.reload()
        click(p, "登记公开引用")
        editor = dialog(p)
        expect(editor.get_by_label("标题")).to_have_value("")
        editor.get_by_label("引用类型").select_option("law")
        title = "合成法规版本"
        editor.get_by_label("标题").fill(title)
        editor.get_by_label("允许留存这些公开定位信息").check()
        click(editor, "保存引用")
        expect(p.get_by_text(title, exact=True)).to_be_visible()
        expect(p.get_by_text("待核", exact=True)).to_be_visible()
        click(p, "更新与核验")
        editor.get_by_label("版本", exact=True).fill("合成修订版")
        editor.get_by_label("允许留存这些公开定位信息").check()
        click(editor, "保存引用")
        expect(p.get_by_text("第 2 版", exact=True)).to_be_visible()
        p.get_by_text("查看历史版本", exact=False).click()
        expect(p.get_by_text("已替代", exact=True)).to_be_visible()
        click(p, "证据管理")
        p.get_by_title("本案检索", exact=True).click()
        expect(p.get_by_label("检索已纳入原文")).to_have_value("")
        expect(p.get_by_text(title, exact=True)).to_have_count(0)
        # 空案提交真实本地检索，已登记的法源不应成为本案材料命中。
        p.get_by_label("检索已纳入原文").fill(title)
        click(p, "开始检索")
        expect(p.get_by_text("0 段命中", exact=True)).to_be_visible(timeout=15000)
        click(p, "法律研究")
        click(p, "法律检索")
        expect(p.get_by_text(title, exact=True).first).to_be_visible()
        expect(p.get_by_label("法律问题")).not_to_have_value(title)
        assert not any(
            "pkulaw." in u or u.endswith(("/legal/confirm", "/legal/balance"))
            for u in calls
        )

        lead = Browser(runtime, users, "lead").sign_in()
        helper = Browser(runtime, users, "assistant").sign_in()
        successor = Browser(runtime, users, "successor").sign_in()
        for person in (lead, helper, successor):
            stack.callback(person.logout)
        add(lead, case, "assistant", helper)
        other = account(stack, browser, url, users, "assistant")
        other.goto(p.url)
        expect(other.get_by_text("当前不可用", exact=True)).to_be_visible()
        expect(button(other, "法律研究")).to_have_count(0)
        expect(other.get_by_text(title, exact=True)).to_have_count(0)
        post(
            lead,
            case + "/handover",
            {
                "new_lead_id": data(successor.session())["membership_id"],
                "reason": "交接",
            },
            info(lead, case)["revision"],
            "handover",
        )
        expect(button(p, "登记公开引用")).to_have_count(0, timeout=20000)
        expect(p.get_by_text(title, exact=True)).to_have_count(0)
