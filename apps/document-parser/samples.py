"""Generate small, public synthetic fixtures in an empty project-local test directory."""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import pymupdf
from docx import Document
from legacy import ROOT, office_command
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont


def build(dest, legacy=False):
    if (
        not dest.is_relative_to(ROOT / ".local")
        or not dest.is_dir()
        or any(dest.iterdir())
    ):
        raise ValueError("需要项目内独立的空白测试目录")
    doc = Document()
    doc.add_heading("还款安排", 1)
    doc.add_paragraph("收款金额200000元")
    doc.add_table(1, 1).cell(0, 0).text = "2025-04-03"
    source = dest / "example.docx"
    doc.save(source)
    if legacy:
        office_command(dest, source, "doc:MS Word 97")
        return
    book = Workbook()
    sheet = book.active
    sheet.title = "流水"
    sheet.append(
        [
            "交易时间",
            "金额",
            "币种",
            "付款方",
            "收款方",
            "账号",
            "摘要",
            "余额",
            "交易方向",
        ]
    )
    sheet.append(
        [
            "2025-04-03",
            "200000.00",
            "CNY",
            "甲",
            "乙",
            "000123",
            "借款",
            "240000.00",
            "收入",
        ]
    )
    book.save(dest / "example.xlsx")
    with pymupdf.open() as pdf:
        for line in ("借款合同", "还款安排"):
            page = pdf.new_page()
            page.insert_text((100, 120), line, fontname="china-s", fontsize=24)
        pdf.save(dest / "example.pdf")
    img = Image.new("RGB", (930, 630), (240, 240, 240))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 46)
    draw.text((375, 130), "10:30", fill=(96, 96, 96), font=font)
    draw.rounded_rectangle((310, 210, 840, 315), radius=12, fill=(149, 236, 105))
    draw.text((340, 230), "明天还你200000元", fill="black", font=font)
    draw.rounded_rectangle((85, 380, 510, 490), radius=12, fill="white")
    draw.text((105, 400), "请按时付款", fill="black", font=font)
    img.save(dest / "example.png")


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve(), "--legacy" in sys.argv[2:])
