"""A known nine-column row carried through source geometry and local PP-Structure."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import install_structure
from run import deny_network, parse

HEADERS = [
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
VALUES = [
    "2026-03-07",
    "1200.50",
    "CNY",
    "张某",
    "王某",
    "001234",
    "借款",
    "3500",
    "支出",
]


def test_bank_pdf():
    doc = pymupdf.open()
    for i in range(2):
        page = doc.new_page(width=1500, height=600)
        for j, row in enumerate((HEADERS, VALUES)):
            for n, v in enumerate(row):
                page.insert_text(
                    (n * 155 + 15, 50 + j * 60), v, fontsize=12, fontname="china-s"
                )
        page.insert_text(
            (15 + 155 * 6, 170), "用途续行", fontsize=12, fontname="china-s"
        )
    for i in ("1", "2"):
        out = parse("pdf", doc.tobytes(), part=i)
        txs = [u for u in out["units"] if u["kind"] == "TRANSACTION"]
        assert len(txs) == 1
        assert txs[0]["quality"]["fields"]["amount"]["normalized"] == "1200.50"
        assert txs[0]["location"]["page"] == int(i)
        assert "STATEMENT_CONTINUATION" in {iss["code"] for iss in out["issues"]}


@pytest.mark.skipif(not install_structure.valid(), reason="PP-Structure 模型缺失")
def test_bank_image():
    sys.addaudithook(deny_network)
    im = Image.new("RGB", (1710, 540), "white")
    draw = ImageDraw.Draw(im)
    for row in range(6):
        draw.line((45, 40 + 90 * row, 1665, 40 + 90 * row), fill="black", width=2)
    for col in range(10):
        draw.line((45 + 180 * col, 40, 45 + 180 * col, 490), fill="black", width=2)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 27)
    for j, row in enumerate((HEADERS, VALUES, VALUES, VALUES, VALUES)):
        for n, v in enumerate(row):
            draw.text(
                (135 + n * 180, 85 + j * 90), v, anchor="mm", fill="black", font=font
            )
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    out = parse("png", buf.getvalue())
    cells = [u for u in out["units"] if u["quality"].get("cell")]
    print("Detected cells", len(cells))
    print("Issues", [i["code"] for i in out["issues"]])
    print("OCR", ascii([u["text"] for u in out["units"][:18]]))
    assert any(u["quality"]["cell"]["model"] == "PP-Structure zh" for u in cells)
    txs = [u for u in out["units"] if u["kind"] == "TRANSACTION"]
    assert len(txs) == 4
    assert all(not tx["quality"]["missing"] for tx in txs)
    assert txs[0]["quality"]["fields"]["amount"]["normalized"] == "1200.50"
    assert txs[0]["quality"]["fields"]["summary"]["location"]["type"] == "page"
