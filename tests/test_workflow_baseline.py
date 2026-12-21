"""EW-D 对照。保留原版逐段入口和同一组可复现的录入操作。"""

from contextlib import ExitStack
from time import perf_counter

import pytest
from playwright.sync_api import expect

from tests.test_case_ui import account, button, click, enroll_accounts, new_case
from tests.test_parsing_ui import preview, send


def ordinary(n):
    return [f"以下内容属于材料附记第{i:02}段。" for i in range(1, n + 1)]


@pytest.mark.parametrize("size", [10, 30])
def test_manual_path(web, size):
    browser, url, users, admin = web
    if size == 10:
        enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, f"手工核验对照{size}")
        name = "附记.txt"
        lines = ordinary(size)
        send(p, [(name, "\n".join(lines).encode())])
        click(preview(p, name), "开始解析")
        expect(p.get_by_test_id("parsed-text")).to_be_visible(timeout=120000)
        begin = perf_counter()
        for line in lines:
            p.get_by_label("筛选解析片段").fill(line)
            expect(p.get_by_test_id("source-text")).to_have_text(line)
            p.get_by_label("复核依据").fill("已比对附记")
            click(p, "采纳")
            expect(button(p, "采纳")).to_have_count(0)
        click(p, "回到原始文件与纳入决定")
        for i in range(size):
            summary = p.get_by_text("核验与纳入", exact=True).nth(i)
            summary.click()
            form = summary.locator("..")
            form.get_by_label("核验依据").fill("已核对来源和附记")
            click(form, "记录决定")
            expect(p.get_by_text("已纳入", exact=True)).to_have_count(i + 1)
        print(
            "EW-D 逐段核验至纳入",
            size,
            "段，点击",
            3 * size + 1,
            "填写",
            3 * size,
            "自动化秒",
            round(perf_counter() - begin, 2),
            flush=True,
        )
