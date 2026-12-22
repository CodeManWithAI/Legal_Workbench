"""UI-03 / UI-04。三份合成材料，丢弃已成功写入的响应，凭原请求查询回执。"""

from contextlib import ExitStack

from playwright.sync_api import expect

from tests.test_browser import shot
from tests.test_case_ui import button, click, new_case
from tests.test_parsing_ui import batch
from tests.test_workflow_desktop import signed_in_page


def test_review_desk_receipt(web):
    browser, url, users, _ = web
    with ExitStack() as stack:
        page = signed_in_page(stack, browser, url, users)
        page.set_viewport_size({"width": 1366, "height": 768})
        new_case(page, "连续核验与回执")
        batch(page, [
            ("说明一.txt", "第一页材料说明。".encode()),
            ("说明二.txt", "第二页材料说明。".encode()),
            ("说明三.txt", "第三页材料说明。".encode()),
        ])
        page.set_default_timeout(20000)
        desk = page.get_by_test_id("review-desk")
        panel = desk.get_by_role("region", name="整理结果")
        checkbox = panel.get_by_label("选择当前范围可纳入内容")
        expect(checkbox).to_be_enabled(timeout=120000)
        expect(desk.get_by_test_id("source-text")).to_be_visible()
        shot(page, "desk-review")
        for width, height in [(1920, 1080), (1093, 614), (390, 844), (1366, 768)]:
            page.set_viewport_size({"width": width, "height": height})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
        grip = desk.get_by_role("separator", name="材料栏宽度")
        grip.press("ArrowRight")
        expect(grip).to_have_attribute("aria-valuenow", "22")
        click(page, "全屏")
        expect(button(page, "退出全屏")).to_be_visible()
        click(page, "退出全屏")
        # 保持浏览器自身的 HTTPS 校验。只在隔离页面内模拟成功响应未送到业务代码。
        keys = []
        page.on("request", lambda r: keys.append(r.headers["idempotency-key"])
                if r.url.endswith("/batch-reviews") and r.method == "POST" else None)
        page.evaluate("""() => {
          const send = window.fetch.bind(window)
          let dropped = false
          window.fetch = async (input, init) => {
            const response = await send(input, init)
            if (!dropped && response.url.endsWith('/batch-reviews') && response.status === 200) {
              dropped = true
              await response.arrayBuffer()
              throw new TypeError('模拟回执丢失')
            }
            return response
          }
        }""")
        if not button(page, "上一件").is_enabled():
            click(page, "下一件")
        click(page, "上一件")
        expect(checkbox).to_be_enabled(timeout=120000)
        assert not keys
        first = desk.get_by_test_id("source-text").inner_text()
        checkbox.check()
        click(page, "核验并下一件")
        modal = page.get_by_role("dialog", name="核对本件范围")
        modal.get_by_label("共同核验依据").fill("已逐段核对原文。")
        click(modal, "确认核验并继续")
        expect(button(modal, "查询回执")).to_be_visible()
        expect(desk.get_by_test_id("source-text")).to_have_text(first)
        click(modal, "查询回执")
        expect(modal).to_have_count(0)
        expect(page.get_by_text("已核验并纳入 · 回执", exact=False)).to_be_visible()
        expect(desk.get_by_test_id("source-text")).not_to_have_text(first)
        assert len(keys) == 2 and keys[0] == keys[1]
