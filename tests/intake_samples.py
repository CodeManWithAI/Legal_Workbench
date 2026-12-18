"""仅生成虚构的本地收件样本，文件和清单位于 .local。"""

import io
import json
from hashlib import sha256
from random import Random

from caseaxis.runtime import ROOT
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas


def samples():
    pdf = io.BytesIO()
    doc = canvas.Canvas(pdf, invariant=1)
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    doc.setFont("STSong-Light", 24)
    for i, line in enumerate(
        [
            "模拟材料 01    借条",
            "甲方向乙方借款人民币伍拾万元整。",
            "2026 年 9 月 1 日",
            "仅供案轴收件测试",
        ]
    ):
        doc.drawString(60, 740 - 60 * i, line)
    doc.save()
    yield "01-模拟借条.pdf", pdf.getvalue()
    for i, (title, body, fmt) in enumerate(
        [
            ("转账回单", "转账金额    450,000.00 元", "JPEG"),
            ("聊天截图", "甲方    这笔投资款已收到。", "PNG"),
        ],
        2,
    ):
        img = Image.new("RGB", (1152, 1000), "white")
        if fmt == "PNG":
            img.paste(
                Image.frombytes(
                    "RGB", (1152, 728), Random(303).randbytes(1152 * 728 * 3)
                ),
                (0, 272),
            )
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 36)
        for j, line in enumerate(
            [f"模拟材料 0{i}    " + title, body, "仅供案轴测试    2026-09-02"]
        ):
            draw.text((50, 32 + j * 72), line, fill="#164b4c", font=font)
        out = io.BytesIO()
        img.save(out, fmt)
        yield f"0{i}-模拟{title}." + ("png" if fmt == "PNG" else "jpg"), out.getvalue()


def generate():
    folder = ROOT / ".local" / "intake-samples"
    folder.mkdir(exist_ok=True)
    manifest = []
    for i, (name, body) in enumerate(samples()):
        (folder / name).write_bytes(body)
        manifest.append(
            {
                "original_name": name,
                "size_bytes": len(body),
                "sha256": sha256(body).hexdigest(),
                "receiver": ["lead", "assistant", "lead"][i],
                "uploader": "assistant",
                "provider": ["模拟甲", "模拟银行", "模拟乙"][i],
                "received_at": f"2026-09-0{i + 3}T10:15:00+08:00",
            }
        )
    (folder / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return folder


if __name__ == "__main__":
    print(generate())
