"""隔离库 + Chrome，从正式收件到逐件解析及律师核验。不调用云端。"""

import io
import subprocess
from contextlib import ExitStack
from hashlib import sha256

import pytest
from caseaxis.runtime import ROOT
from PIL import Image, ImageFilter
from playwright.sync_api import expect
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from tests.support import Browser
from tests.test_browser import sign_in
from tests.test_case_team import add
from tests.test_case_ui import account, button, click, enroll_accounts, new_case
from tests.test_intake_ui import article, decide, fill, logout_page
from tests.test_org_access import grant

PARSER = ROOT / ".local/parser-venv/Scripts/python.exe"
pytestmark = pytest.mark.skipif(not PARSER.is_file(), reason="需先安装独立本地解析环境")


def send(p, files):
    click(p, "证据收件")
    fill(
        p,
        [
            {"name": name, "mimeType": "application/octet-stream", "buffer": data}
            for name, data in files
        ],
    )
    click(p, "确认来源并传输")
    expect(button(p, "确认提交")).to_be_enabled(timeout=30000)
    click(p, "确认提交")
    for name, _ in files:
        expect(button(article(p, name), "下载只读原件")).to_be_visible(timeout=120000)


def preview(p, name):
    row = article(p, name)
    row.get_by_text("核对来源", exact=True).click()
    row.get_by_label("核对决定").select_option("CHECKED")
    row.get_by_label("核对意见").fill("核对合成材料交付记录")
    expect(button(row, "仅核对")).to_be_visible()
    click(row, "核对并解析")
    modal = p.get_by_role("dialog", name="解析预览")
    expect(modal).to_be_visible(timeout=20000)
    expect(modal).to_contain_text("预计外部服务费用")
    expect(modal).to_contain_text("仅使用本地处理")
    return modal


def test_parse_review_and_return(web, runtime):
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    name = "模拟借据.txt"
    quote = "借款金额为120000元。"
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        errors, submits = [], []
        p.on("pageerror", lambda e: errors.append(e.name))
        p.on(
            "request",
            lambda r: (
                submits.append(r.post_data_json)
                if r.url.endswith("/parsing/batches") and r.method == "POST"
                else None
            ),
        )
        new_case(p, "模拟核对与受理")
        link = p.url.split("?")[0]
        case = "/api/v1" + link[len(url) :]
        send(p, [(name, (quote + "\r\n约定下月归还。").encode())])
        click(preview(p, name), "关闭预览")
        assert not submits
        click(p, "返回回执")
        expect(article(p, name)).to_contain_text("收件已核对")
        click(article(p, name), "查看解析与复核")
        p.get_by_label("选择 " + name, exact=True).check()
        click(p, "预览解析 · 1 件")
        click(p, "开始解析")
        expect(p.get_by_test_id("parsed-text")).to_have_text(quote, timeout=120000)
        expect(p.get_by_test_id("source-text")).to_have_text(quote)
        expect(p.get_by_text("材料健康报告", exact=True)).to_be_visible()
        click(p, "仅看当前批次")
        expect(button(p, "查看全案")).to_be_visible()
        p.reload()
        expect(p.get_by_test_id("source-text")).to_have_text(quote, timeout=30000)
        assert len(submits) == 1 and submits[0]["local_only"] is True
        leader = Browser(runtime, users, "lead").sign_in()
        helper = Browser(runtime, users, "assistant").sign_in()
        stack.callback(helper.logout)
        stack.callback(leader.logout)
        member = add(leader, case, "assistant", helper)
        grant(leader, case, member, "read_original")
        grant(leader, case, member, "edit_split")
        a = account(stack, browser, url, users, "assistant")
        a.goto(p.url)
        expect(a.get_by_test_id("source-text")).to_have_text(quote, timeout=15000)
        expect(button(a, "采纳")).to_have_count(0)
        expect(button(a, "重新解析")).to_have_count(0)
        click(a, "领取复核")
        a.get_by_label("修改建议或补录原文").fill("借款金额为120000元。")
        a.get_by_label("复核依据").fill("已逐字核对")
        click(a, "提交建议")
        expect(button(a, "领取复核")).to_be_visible()
        click(p, "刷新进度")
        p.get_by_text("建议与决定历史", exact=False).first.click()
        expect(p.get_by_text("已逐字核对", exact=True)).to_be_visible()
        p.get_by_label("复核依据").fill("确认该段与原文一致")
        click(p, "采纳")
        expect(button(p, "采纳")).to_have_count(0)
        click(p, "回到原始文件与纳入决定")
        expect(p.get_by_text("核验与纳入", exact=True).first).to_be_visible()
        p.get_by_text("核验与纳入", exact=True).first.click()
        p.get_by_label("核验依据").first.fill("已核对该笔金额")
        click(p, "记录决定")
        expect(p.get_by_text("已纳入", exact=True).first).to_be_visible()
        click(a, "成本与用量")
        expect(a.get_by_text("仅本案主办可查看费用与用量。")).to_be_visible()
        assert a.evaluate("async path => (await fetch(path)).status", case + "/parsing/usage") == 403
        expect(p.get_by_text("本件用量与费用")).to_have_count(0)
        click(p, "成本与用量")
        expect(p.get_by_text("实际外部费用")).to_be_visible()
        expect(p.get_by_role("row").filter(has_text=name).first).to_be_visible()
        p.reload()
        expect(p.get_by_text("本地调用")).to_be_visible()
        click(p, "← 选择其他案件")
        expect(p.get_by_role("heading", name="成本与用量")).to_be_visible()
        click(p, "模拟核对与受理")
        expect(p.get_by_text("实际外部费用")).to_be_visible()
        logout_page(a)
        logout_page(p)
        expect(a.get_by_test_id("source-text")).to_have_count(0)
        assert not errors


def office_files(tmp_path):
    subprocess.run(
        [
            str(PARSER),
            "-I",
            "-c",
            """
from docx import Document
from openpyxl import Workbook
document = Document()
document.add_heading('借款合同', level=1)
document.add_paragraph('履行期限为三个月。')
document.save('contract.docx')
book = Workbook()
ws = book.active
ws.title = '流水'
ws.append(['交易时间', '交易金额', '币种', '付款方', '收款方', '账号', '摘要', '余额', '交易方向'])
ws.append(['2026-01-02', 120000, 'CNY', '甲', '乙', '00123456', '还款', 20000, '支出'])
book.save('payments.xlsx')
""",
        ],
        cwd=tmp_path,
        check=True,
        timeout=60,
    )
    pdf = io.BytesIO()
    canvas = Canvas(pdf, pagesize=(350, 450))
    canvas.drawString(40, 350, "Loan reference A-03")
    canvas.save()
    return [
        ("模拟合同.docx", (tmp_path / "contract.docx").read_bytes()),
        ("模拟流水.xlsx", (tmp_path / "payments.xlsx").read_bytes()),
        ("模拟原文.pdf", pdf.getvalue()),
        (
            "模拟会话.json",
            (ROOT / "apps/document-parser/wechat-example.json").read_bytes(),
        ),
    ]


def batch(p, files):
    send(p, files)
    for name, _ in files:
        decide(article(p, name), "CHECKED", "合成样本来源已核")
    click(article(p, files[0][0]), "查看解析与复核")
    p.get_by_label("全选待解析材料").check()
    click(p, f"预览解析 · {len(files)} 件")
    with p.expect_response(
        lambda r: r.url.endswith("/parsing/batches") and r.request.method == "POST"
    ) as response:
        click(p, "开始解析")
    assert response.value.status == 202


def opened(p, name):
    p.get_by_role("button").filter(has_text=name).first.click()
    expect(p.get_by_role("heading", name=name, exact=True)).to_be_visible(timeout=30000)
    expect(p.get_by_text("原件对照", exact=True)).to_be_visible(timeout=240000)


def test_office_chat_and_pdf(web, tmp_path):
    browser, url, users, _ = web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "批量解析与原件对照")
        files = office_files(tmp_path)
        batch(p, files)
        opened(p, "模拟合同.docx")
        expect(p.get_by_test_id("source-text")).to_contain_text("借款合同")
        p.get_by_label("筛选解析片段").fill("履行期限")
        expect(p.get_by_test_id("source-text")).to_contain_text("三个月")
        opened(p, "模拟流水.xlsx")
        p.get_by_label("筛选解析片段").fill("A2:I2")
        expect(p.get_by_test_id("source-text")).to_contain_text("00123456")
        expect(p.get_by_test_id("source-text")).to_contain_text("支出")
        expect(p.get_by_test_id("source-text")).to_contain_text("2026-01-02")
        opened(p, "模拟原文.pdf")
        expect(p.locator("canvas")).to_be_visible(timeout=30000)
        expect(p.get_by_test_id("region")).to_have_css("opacity", "1")
        opened(p, "模拟会话.json")
        p.get_by_label("筛选解析片段").fill("20万元")
        expect(p.get_by_test_id("source-text")).to_contain_text("下个月还你20万元")
        expect(p.get_by_test_id("source-text").locator("..")).to_contain_text(
            "请问具体是哪一天"
        )
        expect(p.get_by_text("缺失聊天附件", exact=False)).to_be_visible()
        expect(p.get_by_text("消息断档", exact=False)).to_be_visible()
        p.get_by_label("筛选解析片段").fill("附件未提供")
        expect(p.get_by_test_id("source-text")).to_contain_text("audio")
        click(p, "返回回执")
        expect(article(p, "模拟会话.json")).to_be_visible()
        logout_page(p)
        sign_in(p, users, "observer")
        expect(p.get_by_text("暂无可访问案件")).to_be_visible()
        for content in [
            "下个月还你20万元",
            "材料健康报告",
            "缺失聊天附件",
            "模拟流水.xlsx",
        ]:
            expect(p.get_by_text(content, exact=False)).to_have_count(0)
        logout_page(p)


def test_media_jump(web):
    directory = ROOT / ".local/media-tools/fixtures"
    files = ("speech.wav", "speech.mp4", "image-0.png")
    if not all((directory / name).exists() for name in files):
        pytest.skip("需运行媒体组件的合成样本准备脚本")
    browser, url, users, _ = web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "模拟音视频与原图定位")
        batch(p, [(name, (directory / name).read_bytes()) for name in files])
        for name, tag in [("speech.wav", "audio"), ("speech.mp4", "video")]:
            opened(p, name)
            expect(p.locator(tag)).to_be_visible(timeout=30000)
            p.get_by_role("button").filter(has_text="00:").first.click()
            click(p, "从此处播放")
            p.wait_for_function(
                "tag => document.querySelector(tag)?.currentTime > 0", arg=tag
            )
        opened(p, "image-0.png")
        expect(p.locator("canvas")).to_be_visible(timeout=30000)
        expect(p.get_by_test_id("region")).to_have_css("opacity", "1")
        p.set_viewport_size({"width": 390, "height": 844})
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        p.set_viewport_size({"width": 1400, "height": 910})
        logout_page(p)


def test_identity_version_and_history(web):
    browser, url, users, _ = web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "跨材料同名核查")
        texts = ["借款人张某，案卷编号甲。", "收款人张某，案卷编号乙。", "第三份说明。"]
        batch(p, [(f"记录{i}.txt", value.encode()) for i, value in enumerate(texts)])
        opened(p, "记录0.txt")
        same_name = p.locator("div.border-l-2").filter(has_text="同名主体待核").last
        expect(same_name).to_be_visible(timeout=60000)
        click(same_name, "查看另一份材料的原文")
        expect(p.get_by_test_id("source-text")).to_contain_text("案卷编号乙")
        same_name.get_by_text("核对身份关联", exact=True).click()
        same_name.get_by_label("关联核验依据").fill("模拟证件及实名记录另经逐一复核")
        click(same_name, "确认此关联")
        expect(same_name.get_by_text("关联已确认")).to_be_visible()
        click(p, "重新解析")
        click(p, "确认重新解析")
        expect(button(p, "与上一版比较")).to_be_visible(timeout=60000)
        click(p, "与上一版比较")
        expect(p.get_by_text("识别文字未变化。", exact=True)).to_be_visible(
            timeout=60000
        )
        p.get_by_label("解析版本").select_option(index=1)
        expect(p.get_by_text("历史版本", exact=True)).to_be_visible()
        expect(p.get_by_test_id("source-text")).to_contain_text("案卷编号乙")
        expect(button(p, "采纳")).to_have_count(0)
        logout_page(p)


def test_format_negotiation_and_limits(web):
    """真实 Chrome 校验现行协议，并在浏览器侧裁去新增字段复现旧协议。"""
    browser, url, users, _ = web
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "格式与限额演练")
        with p.expect_response("**/intake-options") as res:
            click(p, "证据收件")
        limits = res.value.json()["data"]["limits"]
        click(p, "新建收件单")
        chooser = p.get_by_label("选择材料")
        expect(chooser).to_be_visible()
        assert {".docx", ".txt", ".json", ".mp4", ".xlsx"} <= set(
            chooser.get_attribute("accept").split(",")
        )

        # 只操作本地选择器，不把上限样本传给服务。
        def pick(entries):
            chooser.evaluate(
                """(el, entries) => {
                const dt = new DataTransfer()
                for (const [name, n] of entries) dt.items.add(new File([new Uint8Array(n)], name))
                el.files = dt.files
                el.dispatchEvent(new Event('change', { bubbles: true }))
            }""",
                entries,
            )

        pick(
            [["越界.txt", limits["max_file"] + 1], ["空白.json", 0], ["不接收.zip", 1]]
        )
        for message in ("超出单件限制", "空文件", "不支持的格式"):
            expect(p.get_by_text(message, exact=False)).to_be_visible()
        pick([["边界.txt", limits["max_file"]]])
        expect(p.get_by_text("1. 边界.txt", exact=True)).to_be_visible()
        pick([[f"演示{i}.txt", 2] for i in range(limits["max_items"])])
        expect(p.get_by_text("超出本批件数或总大小限制。")).to_be_visible()
        p.evaluate("""() => {
          const send = window.fetch.bind(window)
          window.fetch = async (...args) => {
            const r = await send(...args)
            if (!r.ok || !r.url.endsWith('/intake-options')) return r
            const body = await r.json()
            body.data.formats = ['pdf','jpg','jpeg','png']
            delete body.data.format_details
            delete body.data.parsing_enabled
            return Response.json(body)
          }
        }""")
        click(p, "案件概览")
        click(p, "证据收件")
        click(p, "新建收件单")
        expect(chooser).to_have_attribute("accept", ".pdf,.jpg,.jpeg,.png")
        pick([["旧服务不支持.docx", 1]])
        expect(p.get_by_text("不支持的格式", exact=False)).to_be_visible()
        expect(p.get_by_label("提供人")).to_have_count(0)
        logout_page(p)


def test_assistant_draft_lawyer_split_and_withdraw(web, runtime):
    browser, url, users, admin = web
    enroll_accounts(users, admin)
    name = "三段合成记录.txt"
    lines = ["借款协议。", "转账回单。", "催告送达。"]
    raw = "\n".join(lines).encode()
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "助理拟稿与律师分段")
        link = p.url.split("?")[0]
        case = "/api/v1" + link[len(url) :]
        leader = Browser(runtime, users, "lead").sign_in()
        helper = Browser(runtime, users, "assistant").sign_in()
        stack.callback(helper.logout)
        stack.callback(leader.logout)
        member = add(leader, case, "assistant", helper)
        grant(leader, case, member, "read_original")
        grant(leader, case, member, "edit_split")
        send(p, [(name, raw)])
        click(preview(p, name), "开始解析")
        expect(p.get_by_test_id("parsed-text")).to_be_visible(timeout=120000)
        for line in lines:
            p.get_by_label("筛选解析片段").fill(line)
            expect(p.get_by_test_id("source-text")).to_have_text(line)
            p.get_by_label("复核依据").fill("原话与本段一致")
            click(p, "采纳")
            expect(button(p, "采纳")).to_have_count(0)
        click(p, "回到原始文件与纳入决定")
        for n in range(3):
            summary = p.get_by_text("核验与纳入", exact=True).nth(n)
            summary.click()
            form = summary.locator("..")
            form.get_by_label("核验依据").fill("已核实归属、来源和金额")
            click(form, "记录决定")
            expect(p.get_by_text("已纳入", exact=True)).to_have_count(n + 1)
        a = account(stack, browser, url, users, "assistant")
        a.goto(link + "?tab=证据材料库")
        click(a, "拆分与归并")
        for n in (1, 2, 3):
            if n > 1:
                click(a, "＋ 新增一组")
            a.get_by_label(f"证据名称 {n}").fill(f"登记条目 {n}")
            a.get_by_label(f"添加片段 {n}").select_option(index=n)
        click(a, "提交律师复核")
        expect(button(a,"确认生成证据条目")).to_have_count(0)
        click(a, "打开草稿")
        expect(button(a, "确认生成条目")).to_have_count(0)
        logout_page(a)
        p.reload()
        click(p, "拆分与归并")
        click(p, "打开草稿")
        p.get_by_placeholder("整理说明或决定依据").fill("按三段不同材料核对完成")
        click(p, "确认生成条目")
        expect(p.get_by_text("已确认", exact=True).first).to_be_visible()
        click(p, "证据条目")
        expect(p.get_by_text("正式条目 · 3")).to_be_visible()
        expect(p.get_by_role("button", name="展开全部原文")).to_be_visible()
        p.locator("summary").filter(has_text="登记条目").first.click()
        revoke = p.locator("summary:visible").filter(has_text="撤销逻辑拆分").first
        revoke.click()
        form = revoke.locator("..")
        form.get_by_placeholder("撤销原因").fill("模拟撤销核对")
        click(form, "确认撤销")
        expect(p.get_by_text("正式条目 · 2")).to_be_visible()
        click(p, "返回收件")
        expect(article(p, name)).to_contain_text(sha256(raw).hexdigest())
        with p.expect_download() as saved:
            click(article(p, name), "下载只读原件")
        assert saved.value.path().read_bytes() == raw
        logout_page(p)


def health_files():
    picture = ROOT / ".local/media-tools/fixtures/image-0.png"
    if not picture.is_file():
        pytest.skip("需准备合成画面样本")
    png = io.BytesIO()
    with Image.open(picture) as original:
        original.filter(ImageFilter.GaussianBlur(radius=2)).save(png, "PNG")
    pdf = io.BytesIO()
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    card = Canvas(pdf, pagesize=(360, 500))
    card.setFont("STSong-Light", 14)
    card.drawString(40, 260, "第3页 共5页")
    card.showPage()
    card.showPage()
    card.save()
    return [
        ("待核页码.pdf", pdf.getvalue()),
        ("模糊截图.png", png.getvalue()),
        ("重复一.txt", b"Shared example"),
        ("重复二.txt", b"Shared example"),
        (
            "缺失语音.json",
            (ROOT / "apps/document-parser/wechat-example.json").read_bytes(),
        ),
        ("未知版本.json", b'{"version":"caseaxis.wechat.v999","messages":[]}'),
    ]


def test_health_and_supplement(web):
    browser, url, users, _ = web
    files = health_files()
    with ExitStack() as stack:
        p = account(stack, browser, url, users, "lead")
        new_case(p, "健康报告与补录")
        batch(p, files)
        opened(p, "待核页码.pdf")
        report = p.locator("section").filter(
            has=p.get_by_role("heading", name="材料健康报告")
        )
        for label in (
            "重复材料 · 1 项",
            "未覆盖片段 · 1 项",
            "缺失聊天附件 · 1 项",
            "页码不连续或疑似缺页 · 1 项",
            "空白页待核 · 1 项",
            "图像清晰度偏低",
        ):
            expect(report).to_contain_text(label, timeout=120000)
        for word in ("伪造", "虚假", "无效"):
            expect(report).not_to_contain_text(word)
        click(p, "仅看当前批次")
        expect(report).to_contain_text("本次解析批次")
        expect(report).to_contain_text("重复材料 · 1 项")
        p.get_by_label("筛选解析片段").fill("印刷页码")
        expect(p.locator("canvas")).to_be_visible(timeout=30000)
        for n, action in enumerate(("退回", "待补", "采纳"), start=1):
            if action == "采纳":
                p.get_by_label("修改建议或补录原文").fill("第3页 共5页")
            p.get_by_label("复核依据").fill("演练核对印刷页码")
            click(p, action)
            expect(p.get_by_text(f"建议与决定历史 · {n}", exact=True)).to_be_visible()
        expect(report).to_contain_text("页码不连续或疑似缺页 · 1 项")
        expect(report).to_contain_text("未覆盖片段 · 1 项")
        opened(p, "未知版本.json")
        expect(p.get_by_text("未完成范围", exact=False)).to_be_visible()
        expect(button(p, "重试失败范围")).to_be_visible()
        saved = p.url
        logout_page(p)
        sign_in(p, users, "observer")
        p.goto(saved)
        expect(p.get_by_text("案件不存在或不可见")).to_be_visible()
        expect(p.get_by_text("材料健康报告")).to_have_count(0)
        expect(p.get_by_text("重复材料", exact=False)).to_have_count(0)
        logout_page(p)
