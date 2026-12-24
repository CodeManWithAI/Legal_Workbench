"""验收准备包仅操作临时目录与虚构样本。"""

import json
import socket

import pytest
from playwright.sync_api import sync_playwright

from tests import prepare_argument_acceptance as prep


@pytest.fixture
def kit(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(prep.HERE.parent / "apps/model-gateway"))
    import argument_trial

    def forbidden(*args, **kwargs):
        pytest.fail("不应联网或访问供应商配置")

    with monkeypatch.context() as m:
        m.setattr(socket.socket, "connect", forbidden)
        m.setattr(argument_trial.providers, "resolve", forbidden)
        result = prep.build(tmp_path)
    return {k: tmp_path / (v + ".html") for k, v in prep.REPORTS.items()}, result


def test_offline(kit):
    paths, result = kit
    assert result["paid_calls"] == 0 and result["simulated"]
    assert all(
        item["skill"].endswith(".5") for item in result["plan"]["routes"].values()
    )
    assert [row[1:] for row in result["cases"]] == [[5, 5]] * 4
    assert [r[1] for r in result["inquiries"]] == [
        "PASS",
        "AMOUNT",
        "PERFORMANCE",
        "GAP_QUALIFIER",
    ]
    assert result["comparisons"] == [
        ["one-sided", "GAP_EVIDENCE"],
        ["law-only", "GAP_EVIDENCE"],
        ["duplicate", "GAP_REPEATED"],
        ["omitted", "GAP_MISSING"],
    ]
    assert [r[3] for r in result["controls"]] == list(range(5))
    assert all(f.is_file() for f in paths.values())
    assert "第八批已关闭" in paths["lead"].read_text("utf8")
    summary = paths["test"].read_text("utf8")
    assert "0.017924" in summary and "14.063" in summary and "0.024924" not in summary
    assert "同时引用 E01 和 E02" in summary and "后四步未执行" in summary
    assert "UNSUPPORTED_CLAIM / PERFORMANCE" in summary
    for role, path in paths.items():
        if role not in ("lead", "test"):
            assert not any(
                label in path.read_text("utf8")
                for label in ("第八批", "0.017924", "PERFORMANCE", "C20.preread.5")
            )
    cases = json.loads((prep.ASSETS / "cases.json").read_text("utf8"))
    assert len({c["id"] for c in cases}) == len(cases) == 10
    assert len({(c["type"], c["side"]) for c in cases}) == 10
    assert len({c["type"] for c in cases}) == 5
    assert all(len(c["materials"]) == 4 for c in cases)
    for role in ("reviewer1", "reviewer2", "rate"):
        page = paths[role].read_text("utf8")
        assert not any(
            t in page
            for t in (
                "第七批",
                "0.024924",
                "glm-5",
                "deepseek",
                "重大不利证据召回率",
                "常规分析",
                "内部对照",
                "负责人入口",
            )
        )
    paths["lead"].write_text("保留工作副本", "utf8")
    with pytest.raises(FileExistsError):
        prep.build(paths["lead"].parent)
    assert paths["lead"].read_text("utf8") == "保留工作副本"


def test_browser(kit, request, tmp_path):
    if not request.config.getoption("--live"):
        pytest.skip("使用 --live 检查本地 HTML")
    paths, _ = kit
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(offline=True)
        page.set_default_timeout(4000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())

        def open_role(role):
            page.goto(paths[role].as_uri())
            assert page.locator("#root").inner_text().strip()

        def box(key):
            return page.locator(f'[data-k="{key}"]')

        def export(selector, name):
            with page.expect_download() as info:
                page.locator(selector).click()
            path = tmp_path / name
            info.value.save_as(path)
            return path

        for role in paths:
            open_role(role)
            for width in (390, 1366):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth"
                ), role
        open_role("test")
        page_text = page.locator("#root").inner_text()
        assert "第 5 版提示" in page_text and "双引核对" in page_text
        assert "第八批核对结果" in page_text and "后四步未执行" in page_text
        assert "实际发送 1 次" in page_text and "0.017924 元" in page_text
        assert "UNSUPPORTED_CLAIM / PERFORMANCE" in page_text
        assert page_text.count("GAP_EVIDENCE") == 2
        assert "GAP_REPEATED" in page_text and "GAP_MISSING" in page_text
        assert "补证分句复测" in page_text and "拦截 · PERFORMANCE" in page_text
        assert "undefined" not in page_text
        open_role("reviewer1")
        page.locator("summary").first.click()
        page.locator("[data-add]").first.click()
        box("P012_0").fill("第二条 <示例>")
        saved = export("#save", "r.json")
        open_role("reviewer2")
        page.locator("#load").set_input_files(saved)
        assert page.locator("[data-k=P012_0]").count() == 0
        open_role("reviewer1")
        page.locator("#load").set_input_files(saved)
        assert box("P012_0").input_value() == "第二条 <示例>"
        open_role("blind")
        page.locator("#make").click()
        assert page.locator("#packet").count() == 0
        box("caseId").select_option("P01")
        box("edition").select_option(index=1)
        for i in range(3):
            box("group" + str(i)).fill(f"第{i}份 <img src=x>")
        box("checked").select_option(index=1)
        page.locator("#make").click()
        assert page.locator("#packet").is_disabled()
        key = export("#key", "key.json")
        packet = export("#packet", "packet.json")
        table = json.loads(key.read_text("utf8"))
        obj = json.loads(packet.read_text("utf8"))
        assert set(obj) == {"format", "batch", "caseId", "items"}
        assert table["batch"] == obj["batch"]
        assert len(table["groups"]) == len(obj["items"]) == 3
        for x in obj["items"]:
            assert set(x) == {"code", "text"}
            assert table["groups"][x["code"]] == "ABC"[int(x["text"][1])]
        open_role("rate")
        page.locator("#import").set_input_files(key)
        page.get_by_text("文件不符合匿名意见格式", exact=False).wait_for()
        page.locator("#import").set_input_files(packet)
        page.locator("summary").first.click()
        assert page.locator("img").count() == 0
        assert page.locator("summary").count() == 3
        box("who0").fill("评阅代号")
        rating = export("#save", "rating.json")
        open_role("rate")
        page.locator("#load").set_input_files(rating)
        assert box("who0").input_value() == "评阅代号"
        open_role("score")
        box("caseId").select_option("P01")
        box("version").select_option(index=1)
        page.locator("summary").nth(9).click()
        result = page.locator('[data-result="9"][data-group="A"]').first
        for n, d, expected in [
            ("", "", "未执行"),
            ("0", "0", "无样本"),
            ("2", "1", "核对计数"),
            ("1", "2", "漏报阻断"),
        ]:
            box("P01v0m9An").fill(n)
            box("P01v0m9Ad").fill(d)
            assert expected in result.inner_text()
        box("version").select_option(index=2)
        assert "未执行" in result.text_content()
        box("version").select_option(index=1)
        assert "50.00%" in result.text_content()
        pair = page.locator('[data-pair="9"]')
        assert "漏报阻断" in pair.inner_text() and "三组未填齐" in pair.inner_text()
        page.locator("summary").nth(9).click()
        for g in "BC":
            box(f"P01v0m9{g}n").fill("2")
            box(f"P01v0m9{g}d").fill("2")
        assert "待核对配对条件" in pair.inner_text()
        box("P01v0matched").select_option(index=1)
        assert "+50.00 个百分点" in pair.inner_text()
        box("P01v0m9Cd").fill("3")
        assert "标注分母不一致" in pair.inner_text()
        assert "个百分点" not in pair.inner_text()
        box("P01v0m9Cd").fill("2")
        box("P01v0meta0").fill("内部裁决备注")
        box("caseId").select_option("P02")
        box("P02v0matched").select_option(index=1)
        page.locator("summary").nth(9).click()
        for g in "ABC":
            box(f"P02v0m9{g}n").fill("0")
            box(f"P02v0m9{g}d").fill("0")
        assert "P02 无样本" in pair.inner_text()
        for g in "ABC":
            box(f"P02v0m9{g}n").fill("3")
            box(f"P02v0m9{g}d").fill("3")
        assert "+20.00 个百分点" in pair.inner_text()
        report = export("#paired", "paired.json")
        raw = report.read_text("utf8")
        assert "内部裁决备注" not in raw
        obj = json.loads(raw)
        assert obj["practice"] and len(obj["rows"]) == 100
        filled = [r for r in obj["rows"] if r["counts"]]
        assert len(filled) == 1
        row = filled[0]
        assert row["included"] == ["P01", "P02"] and row["missed"] == ["P01 A"]
        assert row["counts"]["A"] == {"n": 4, "d": 5}
        assert row["B_minus_A_pp"] == 20 and row["C_minus_B_pp"] == 0
        assert all(r["B_minus_A_pp"] is None for r in obj["rows"] if not r["counts"])
        box("P02v0matched").select_option("不可比")
        assert "P02 不可比" in pair.inner_text()
        assert "+50.00 个百分点" in pair.inner_text()
        box("version").select_option(index=2)
        assert "暂无可配对案件" in pair.inner_text()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert not errors, errors
        browser.close()
