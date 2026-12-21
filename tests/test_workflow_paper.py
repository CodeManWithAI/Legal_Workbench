"""桌面实测原生及扫描 PDF，按真实输出检验连读、关键字段和定位。"""

import io
import os
from pathlib import Path

import pytest
from caseaxis import parse_jobs
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from tests.test_case_commands import info
from tests.test_parsing import receive, start


def paper():
    raw = io.BytesIO()
    doc = Canvas(raw, pagesize=(595, 842), invariant=1)
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    lines = ["甲方尚未支", "付人民币 50", "万元。"]
    doc.setFont("STSong-Light", 20)
    for n, line in enumerate(lines):
        doc.drawString(80, 680 - n * 30, line)
    doc.showPage()
    image = Image.new("RGB", (1190, 1684), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(
        str(Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"), 40
    )
    for n, line in enumerate(lines):
        draw.text((160, 290 + n * 60), line, fill="black", font=font)
    doc.drawImage(ImageReader(image), 0, 0, 595, 842)
    doc.save()
    return raw.getvalue()


def test_paper(request, monkeypatch):
    if not request.config.getoption("--live"):
        pytest.skip("真实本地 OCR 通过 --live 验证")
    runtime = request.getfixturevalue("runtime")
    accounts = request.getfixturevalue("accounts")
    lead, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [("跨行对照.pdf", paper())]
    )
    run = start(lead, root, body)["runs"][0]["id"]
    for _ in range(5):
        if not parse_jobs.process_one(runtime):
            break
    result = info(lead, root + "/runs/" + run)
    print(
        "EW-B",
        result["status"],
        [u["quality"]["method"] for u in result["units"]],
        [(s["text"], len(s["parts"])) for s in result["passages"]],
        flush=True,
    )
    assert result["status"] == "SUCCEEDED"
    assert len(result["passages"]) == 2
    for page, row in enumerate(result["passages"], 1):
        assert "甲方尚未支付人民币50万元" in row["text"].replace(" ", "")
        assert len(row["parts"]) == 3
        for i, p in enumerate(row["parts"]):
            u = result["units"][(page - 1) * 3 + i]
            assert u["id"] == p["id"] and u["location"]["page"] == page
            assert u["location"]["w"] > 0 and u["location"]["h"] > 0
            assert not p["eligible"] and row["risks"]
