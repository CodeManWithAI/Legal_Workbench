"""Real local model checks. All pixels are generated test inputs."""

from __future__ import annotations

import io
import sys
import time
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / "business-api" / "caseaxis"))

from chat import bubbles
from parsing_relations import compare_units
from protocol import Result
from run import deny_network, parse


def png(im):
    f = io.BytesIO()
    im.save(f, "PNG")
    return f.getvalue()


def font(size):
    return ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)


def slip():
    im = Image.new("RGB", (900, 160), "white")
    ImageDraw.Draw(im).text((40, 50), "还款金额 200000 元", fill="black", font=font(46))
    return im


def test_ocr_offline():
    # Enforce the same no-socket rule as the parser's executable.
    sys.addaudithook(deny_network)
    t = time.monotonic()
    result = parse("png", png(slip()))
    print("OCR elapsed", round(time.monotonic() - t, 3))
    assert len(result["units"]) == 1
    u = result["units"][0]
    assert u["text"].replace(" ", "") == "还款金额200000元"
    assert u["quality"]["engine"] == "PP-OCRv4"
    assert 0.9 <= u["quality"]["confidence"] <= 1
    assert u["location"]["x"] < 0.1 and 0.25 <= u["location"]["y"] <= 0.5
    assert u["candidates"][0]["normalized"] == "200000"


def test_pdf_scan_native_dedup():
    doc = fitz.open()
    p = doc.new_page(width=600, height=500)
    p.insert_text((70, 64), "Native title", fontsize=16)
    p.insert_image(fitz.Rect(60, 100, 510, 180), stream=png(slip()))
    result = parse("pdf", doc.tobytes())
    assert [u["quality"]["method"] for u in result["units"]] == ["NATIVE", "OCR"]
    assert result["units"][1]["location"]["y"] > 0.20
    p.insert_text((80, 153), "200000", render_mode=3, fontsize=17)
    merged = parse("pdf", doc.tobytes())
    assert [u["quality"]["method"] for u in merged["units"]] == ["NATIVE", "NATIVE"]
    assert any(i["code"] == "PDF_CONFLICT" for i in merged["issues"])


def test_deskew_bounds():
    im = Image.new("RGB", (1200, 700), "white")
    draw = ImageDraw.Draw(im)
    for y in range(70, 685, 125):
        draw.line((110, y, 1050, y), fill="black", width=3)
    draw.text((200, 260), "还款金额200000元", fill="black", font=font(50))
    rotated = im.rotate(6, resample=Image.Resampling.BICUBIC, fillcolor="white")
    out = parse("png", png(rotated))
    u = next(u for u in out["units"] if "200000" in u["text"])
    loc = u["location"]
    assert "deskew" in u["quality"]["steps"]
    assert 0.10 < loc["x"] < 0.23 and 0.31 < loc["y"] < 0.48
    assert loc["x"] + loc["w"] <= 1 and loc["y"] + loc["h"] <= 1


def test_long_chat():
    im = Image.new("RGB", (930, 3200), (240, 240, 240))
    draw = ImageDraw.Draw(im)
    draw.text((375, 160), "10:30", fill=(96, 96, 96), font=font(38))
    draw.rounded_rectangle((310, 210, 840, 315), radius=12, fill=(149, 236, 105))
    draw.text((340, 230), "明天还你200000元", fill="black", font=font(46))
    draw.rounded_rectangle((85, 2800, 510, 2910), radius=12, fill="white")
    draw.text((105, 2820), "请按时付款", fill="black", font=font(46))
    res = parse("png", png(im))
    messages = [u for u in res["units"] if u["kind"] == "MESSAGE"]
    assert len(messages) == 2
    assert messages[0]["quality"]["direction"] == "outgoing"
    assert messages[1]["quality"]["direction"] == "incoming"
    assert messages[1]["location"]["y"] > 0.8
    assert messages[0]["quality"]["recorded_time"] in ("10:30", "10：30")
    a, b = [
        {
            "item_id": key,
            "run_id": key,
            "units": [dict(u, id=f"{key}-{i}") for i, u in enumerate(messages)],
        }
        for key in "ab"
    ]
    assert any(p["kind"] == "CHAT_OVERLAP" for p in compare_units([a, b]))


def test_missing_and_recall():
    im = Image.new("RGB", (300, 600), "white")
    loc = {"type": "page", "page": 1, "x": 0, "y": 0, "w": 1, "h": 1}
    u = [
        {
            "text": t,
            "kind": "OCR",
            "quality": {},
            "location": dict(loc, x=0.18, w=0.5, y=0.1 * n, h=0.08),
        }
        for n, t in enumerate(["对方撤回了一条消息", "[语音]"], 1)
    ]
    res = Result()
    bubbles(im, loc, u, res)
    assert {"CHAT_RECALL", "CHAT_MISSING", "CHAT_CONTEXT"} == {
        iss["code"] for iss in res.issues
    }
    assert u[1]["text"] == "[语音]"


def test_chat_overlap_order_and_gap():
    def screenshot(item, texts):
        return {
            "item_id": item,
            "run_id": item,
            "units": [
                {
                    "id": item + str(i),
                    "kind": "MESSAGE",
                    "text": text,
                    "quality": {"direction": "incoming", "message_type": "text"},
                    "location": {
                        "type": "page",
                        "page": 1,
                        "y": i / 10,
                        "order": i + 1,
                    },
                }
                for i, text in enumerate(texts)
            ],
        }

    first = screenshot("a", ["你上个月曾说", "下个月就还款"])
    second = screenshot("b", ["下个月就还款", "我现在还不确定"])
    rel = compare_units([second, first])
    assert next(v for v in rel if v["kind"] == "CHAT_SEQUENCE")["unit_ids"] == [
        "a1",
        "b0",
    ]
    assert sum(len(g["units"]) for g in [first, second]) == 4
    second["units"][0]["quality"]["direction"] = "outgoing"
    assert not compare_units([first, second])
    for group, index in [(first, 1), (second, 4)]:
        for u in group["units"]:
            u["location"] = {"type": "message", "order": index, "conversation": "a1"}
            index += 1
    assert any(v["kind"] == "CHAT_GAP" for v in compare_units([first, second]))


def test_chat_embedded_in_pdf():
    img = Image.new("RGB", (960, 380), (240, 240, 240))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((310, 90, 840, 195), radius=12, fill=(149, 236, 105))
    draw.text((340, 110), "明天还你200000元", fill="black", font=font(46))
    doc = fitz.open()
    page = doc.new_page(width=600, height=300)
    page.insert_text((60, 48), "Screenshot")
    page.insert_image(fitz.Rect(60, 80, 540, 270), stream=png(img))
    result = parse("pdf", doc.tobytes())
    chat = next(u for u in result["units"] if u["kind"] == "MESSAGE")
    assert chat["location"]["page"] == 1 and chat["location"]["x"] > 0.35
    assert chat["quality"]["direction"] == "outgoing"
    assert "200000" in chat["text"]


def test_pen_entry_review():
    im = Image.new("RGB", (700, 220), "white")
    draw = ImageDraw.Draw(im)
    draw.text((35, 80), "手写金额", font=font(44), fill="black")
    # Synthetic blue-ink strokes. This fixture checks routing, not handwriting accuracy.
    for x in (310, 370, 430, 490):
        draw.line(
            [
                (x, 108),
                (x + 6, 85),
                (x + 24, 78),
                (x + 38, 87),
                (x + 39, 114),
                (x + 32, 135),
                (x + 12, 139),
                (x + 3, 129),
                (x, 104),
            ],
            width=5,
            fill=(40, 52, 168),
            joint="curve",
        )
    res = parse("png", png(im))
    assert any(
        i["code"] == "HANDWRITING_CHECK" and i["severity"] == "SERIOUS"
        for i in res["issues"]
    )
    hints = [
        u for u in res["units"] if u["quality"].get("script") == "handwriting_candidate"
    ]
    assert hints and any("second_reading" in u["quality"] for u in hints)
