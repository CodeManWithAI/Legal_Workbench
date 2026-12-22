from contextlib import ExitStack

from caseaxis.runtime import ROOT
from playwright.sync_api import expect

from tests.organization_samples import material
from tests.support import Browser
from tests.test_case_team import add
from tests.test_case_ui import account, button, click, enroll_accounts, new_case
from tests.test_intake_flow import post
from tests.test_intake_ui import article, decide, fill
from tests.test_org_access import grant


def test_library(web, runtime):
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "V04 模拟原件整理")
        link = p.url.split("?")[0]
        c = "/api/v1" + link[len(url) :]
        click(p, "证据目录")
        expect(p.get_by_text("正式条目 · 0")).to_be_visible()
        click(p, "返回收件")
        files = [
            {"name": name, "mimeType": "application/octet-stream", "buffer": raw}
            for name, raw, _ in list(material())[:3]
        ]
        fill(p, files)
        click(p, "确认来源并传输")
        expect(button(p, "确认提交")).to_be_enabled(timeout=30000)
        click(p, "确认提交")
        for name in ["合卷.pdf", "聊天上.png", "聊天下.png"]:
            r = article(p, name)
            expect(button(r, "下载只读原件")).to_be_visible(timeout=90000)
            decide(r, "CHECKED", "模拟核对通过")
        click(article(p, "合卷.pdf"), "定位到材料库")
        p.on("pageerror", lambda err: print("browser exception", str(err)[:200]))
        expect(p.locator("canvas")).to_be_visible(timeout=30000)
        click(p, "下一页")
        expect(p.get_by_text("第 2 / 3 页", exact=True)).to_be_visible()
        p.get_by_label("预览比例").select_option("150")
        canvas = p.locator("canvas")
        canvas.hover(position={"x": 40, "y": 240})
        box = canvas.bounding_box()
        p.mouse.move(box["x"] + box["width"] * 0.05, box["y"] + box["height"] * 0.195)
        p.mouse.down()
        p.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.265)
        p.mouse.up()
        p.get_by_label("原文摘录").fill("银行回单记载转账 450,000 元")
        click(p, "保存标注")
        p.get_by_text("核验与纳入", exact=True).first.click()
        p.get_by_label("核验依据").first.fill("模拟原文已核对")
        click(p, "记录决定")
        expect(p.get_by_text("已纳入", exact=True)).to_be_visible()
        click(p, "选择整页")
        click(p, "定位第 2 页")
        highlight = p.get_by_test_id("region")
        expect(highlight).to_have_css("opacity", "1")
        selected = highlight.bounding_box()
        page_box = canvas.bounding_box()
        assert abs((selected["y"] - page_box["y"]) / page_box["height"] - 0.195) < 0.005
        assert abs(selected["width"] / page_box["width"] - 0.45) < 0.005
        p.screenshot(path=str(ROOT / ".local/org-library.png"), full_page=True)
        click(p, "原始文件")
        p.reload()
        expect(p.get_by_text("原始文件 · 3")).to_be_visible()
        p.screenshot(path=str(ROOT / ".local/desk-originals.png"))
        p.get_by_role("button").filter(has_text="聊天上.png").first.click()
        expect(p.locator("canvas")).to_be_visible()
        p.set_viewport_size({"width": 390, "height": 844})
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        b = Browser(runtime, users, "lead").sign_in()
        assistant = Browser(runtime, users, "assistant").sign_in()
        member = add(b, c, "assistant", assistant)
        grant(b, c, member, "upload")
        a = account(stack, browser, url, users, "assistant")
        a.goto(link)
        click(a, "证据管理")
        expect(button(a, "证据收件")).to_be_visible()
        expect(button(a, "原始材料")).to_have_count(0)
        g = grant(b, c, member, "read_original")
        a.reload()
        click(a, "原始材料")
        expect(a.get_by_text("原始文件 · 3")).to_be_visible()
        a.get_by_role("button").filter(has_text="合卷.pdf").click()
        expect(a.locator("canvas")).to_be_visible(timeout=30000)
        post(
            b,
            c + "/grants/" + g["id"] + "/revoke",
            {"reason": "收回"},
            1,
            "revoke",
            g["id"],
        )
        a.reload()
        expect(a.locator("canvas")).to_have_count(0)
        expect(button(a, "原始材料")).to_have_count(0)
        p.set_viewport_size({"width": 1400, "height": 910})
        p.goto(link + "?tab=证据材料库")
        click(p, "原始文件")
        for name, q in [("聊天上.png", "甲声称已还款"), ("聊天下.png", "乙说是投资款")]:
            p.get_by_role("button").filter(has_text=name).first.click()
            expect(p.locator("canvas")).to_be_visible()
            p.get_by_label("原文摘录").fill(q)
            if name.startswith("聊天下"):
                p.get_by_label("标记为重叠", exact=False).check()
                p.get_by_placeholder("缺失片段、附件或待补原因").fill("语音待补")
            click(p, "保存标注")
            p.get_by_text("核验与纳入", exact=True).first.click()
            p.get_by_label("核验依据").first.fill("演示材料")
            click(p, "记录决定")
            expect(p.get_by_text("已纳入", exact=True)).to_be_visible()
            click(p, "关闭详情")
        click(p, "拆分与归并")
        p.get_by_label("证据名称 1").fill("聊天记录")
        p.get_by_placeholder("证据分类").fill("聊天")
        p.get_by_placeholder("标签，以逗号分隔").fill("转述,核对")
        p.get_by_label("添加片段 1").select_option(index=1)
        p.get_by_label("添加片段 1").select_option(index=1)
        click(p, "上移")
        click(p, "保存草稿")
        click(p, "打开草稿")
        p.get_by_placeholder("整理说明或决定依据").fill("已核对原文")
        click(p, "确认生成证据条目")

        expect(p.get_by_text("正式条目 · 1")).to_be_visible()
        expect(p.get_by_text("乙说是投资款", exact=True).last).to_be_visible()
        expect(p.get_by_text("待补 · 语音待补", exact=True)).to_be_visible()
        expect(p.get_by_text("人工标记重叠或相似", exact=True)).to_be_visible()
        p.get_by_label("检索本案材料").fill("投资款")
        p.get_by_text("条件筛选", exact=True).click()
        p.get_by_label("标签", exact=True).fill("未使用的标签")
        expect(p.get_by_text("正式条目 · 0", exact=True)).to_be_visible()
        p.get_by_label("标签", exact=True).fill("转述")
        p.get_by_label("类型", exact=True).fill("聊天")
        expect(p.get_by_text("正式条目 · 1", exact=True)).to_be_visible()
        p.reload()
        expect(p.get_by_text("正式条目 · 1")).to_be_visible()
        click(p, "展开全部原文")
        p.get_by_role("button").filter(has_text="1 · 聊天上.png").click()
        expect(p.locator("canvas")).to_be_visible()
        click(p, "返回证据条目")


def test_orientation_and_retry(web):
    import io

    from PIL import Image
    from reportlab.pdfgen.canvas import Canvas

    browser, url, users, _admin = web
    pdf = io.BytesIO()
    w = Canvas(pdf, pagesize=(400, 800))
    w.setPageRotation(90)
    w.drawString(60, 260, "Rotation 90 test")
    w.save()
    image = io.BytesIO()
    im = Image.new("RGB", (360, 630), "#ddffee")
    exif = im.getexif()
    exif[274] = 6
    im.save(image, "JPEG", exif=exif)
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "方向验证")
        click(p, "证据收件")
        files = [
            {"name": name, "mimeType": "application/octet-stream", "buffer": body}
            for name, body in [
                ("rotate.pdf", pdf.getvalue()),
                ("direction.jpg", image.getvalue()),
                ("plain.png", list(material())[1][1]),
            ]
        ]
        fill(p, files)
        click(p, "确认来源并传输")
        expect(button(p, "确认提交")).to_be_enabled(timeout=30000)
        click(p, "确认提交")
        for name in ["rotate.pdf", "direction.jpg", "plain.png"]:
            r = article(p, name)
            expect(button(r, "下载只读原件")).to_be_visible(timeout=90000)
            decide(r, "CHECKED", "方向核对")
        click(article(p, "rotate.pdf"), "定位到材料库")
        cv = p.locator("canvas")
        expect(cv).to_be_visible(timeout=30000)
        for name in ["rotate.pdf", "direction.jpg"]:
            click(p, "关闭详情")
            p.get_by_role("button").filter(has_text=name).click()
            expect(cv).to_be_visible(timeout=15000)
            if name.endswith("jpg"):
                assert cv.evaluate("c=>c.width>c.height")
            cv.hover(position={"x": 40, "y": 60})
            box = cv.bounding_box()
            p.mouse.move(box["x"] + 40, box["y"] + 60)
            p.mouse.down()
            p.mouse.move(box["x"] + 220, box["y"] + 130, steps=4)
            p.mouse.up()
            region = p.get_by_test_id("region")
            expect(region).to_have_css("opacity", "1")
            proportion = region.bounding_box()["width"] / box["width"]
            p.get_by_label("预览比例").select_option("150")
            assert (
                abs(
                    region.bounding_box()["width"] / cv.bounding_box()["width"]
                    - proportion
                )
                < 0.005
            )
            p.get_by_label("原文摘录").fill("方向核对 " + name)
            click(p, "保存标注")
            expect(p.get_by_text("方向核对 " + name, exact=True)).to_be_visible()
            click(p, "选择整页")
            click(p, "定位第 1 页")
            expect(region).to_have_css("opacity", "1")
        p.route(
            "**/original?*",
            lambda route: route.fulfill(status=200, body=b"wrong"),
            times=1,
        )
        click(p, "关闭详情")
        p.get_by_role("button").filter(has_text="plain.png").click()
        expect(p.get_by_text("原件读取或摘要核验失败", exact=False)).to_be_visible()
        expect(cv).not_to_be_visible()
        p.route(
            "**/organization/search",
            lambda route: route.fulfill(
                status=503, json={"error": {"message": "模拟中断"}}
            ),
            times=1,
        )
        click(p, "关闭详情")
        click(p, "刷新")
        expect(p.get_by_text("模拟中断", exact=False)).to_be_visible()
        click(p, "重新载入")
        expect(p.get_by_text("原始文件 · 3")).to_be_visible()
