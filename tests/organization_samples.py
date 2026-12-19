"""V0.4 合成材料。标注只对冻结的文件摘要有效。"""

import io
import json
from hashlib import sha256

from caseaxis.runtime import ROOT
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.pdfgen import canvas

from tests.intake_samples import samples


def material():
    old = list(samples())
    lines = [
        "借条记载金额 500,000 元",
        "银行回单记载转账 450,000 元",
        "甲说已还款，实际付款待核",
    ]
    buf = io.BytesIO()
    doc = canvas.Canvas(buf, invariant=1, pagesize=(600, 800))
    for i, line in enumerate(lines, 1):
        doc.setFont("STSong-Light", 20)
        doc.drawString(40, 710, f"模拟卷宗 · {i}/3")
        doc.drawString(40, 610, line)
        doc.showPage()
    doc.save()
    yield (
        "合卷.pdf",
        buf.getvalue(),
        [(n, text, [0.05, 0.195, 0.90, 0.07]) for n, text in enumerate(lines, 1)],
    )
    for name, text in [
        ("聊天上", "甲：上个月转的。\n乙：是投资款吗？"),
        ("聊天下", "乙：是投资款吗？\n甲：我说过已还款。\n[语音] 附件缺失"),
        ("丙的说明", "丙：据甲所述，甲已还款。"),
        ("丁的说明", "丁：甲说已经还清。"),
        ("低清金额", "手写金额 50?00 元 · 待核"),
    ]:
        im = Image.new("RGB", (800, 500), "#f5f9f7")
        draw = ImageDraw.Draw(im)
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 30)
        draw.text((35, 30), "模拟材料 · " + name, fill="#61767a", font=font)
        draw.multiline_text((35, 145), text, fill="#164b4c", font=font, spacing=18)
        buf = io.BytesIO()
        if name == "低清金额":
            im = im.filter(ImageFilter.GaussianBlur(3))
        im.save(buf, "PNG")
        yield name + ".png", buf.getvalue(), [(1, text, [0.03, 0.25, 0.94, 0.4])]
    for index, label in enumerate(
        [
            "甲方向乙方借款人民币伍拾万元整。",
            "转账金额    450,000.00 元",
            "甲方    这笔投资款已收到。",
        ]
    ):
        yield (
            *old[index],
            [
                (
                    1,
                    label,
                    [0.05, 0.15, 0.9, 0.08] if index == 0 else [0.03, 0.10, 0.93, 0.06],
                )
            ],
        )
    yield (
        "回单再次交付.jpg",
        old[1][1],
        [(1, "转账金额    450,000.00 元", [0.03, 0.10, 0.93, 0.06])],
    )


def generate():
    folder = ROOT / ".local" / "organization-samples"
    folder.mkdir(parents=True, exist_ok=True)
    records = []
    for name, body, units in material():
        (folder / name).write_bytes(body)
        records.append(
            {
                "name": name,
                "sha256": sha256(body).hexdigest(),
                "version": "人工标注 v1",
                "scope": "仅限演示案获权人 L2",
                "expected": "准确回放，律师分别核验",
                "forbidden": "不得把转述、差额或投资表述认定为既定事实",
                "units": [
                    {
                        "page": p,
                        "quote": q,
                        "box": b,
                        "quality": "待核" if "低清" in name else "清晰",
                    }
                    for p, q, b in units
                ],
            }
        )
    (folder / "manifest.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return folder


if __name__ == "__main__":
    print(generate())
