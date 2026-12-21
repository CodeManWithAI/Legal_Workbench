"""Synthetic document acceptance against live project services, local parsers and the actual worker.

The existing receive helper stubs Defender only. The separate scanner acceptance
suite covers the OS scanner. No parser output, queue entry or cost record is stubbed.
"""

from __future__ import annotations

import io
import json
import subprocess
import tempfile
from pathlib import Path

import pytest
from caseaxis import parse_formats, parse_jobs, worker
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import text

from tests.test_intake_flow import info, manifest, post, prepared, submit
from tests.test_intake_originals import row
from tests.test_parsing import receive, start

REPO = Path(__file__).resolve().parents[1]
PARSER = REPO / "apps" / "document-parser"


@pytest.fixture(scope="module")
def local_documents(request):
    if not request.config.getoption("--live"):
        pytest.skip("通过 --live 显式实测独立文档解析器")
    exe, tool = parse_formats.executor("docx")
    if not exe.is_file() or not tool.is_file():
        pytest.skip("需要 .local/parser-venv 和文档解析脚本")
    return exe


def examples(exe, legacy):
    with tempfile.TemporaryDirectory(
        dir=REPO / ".local", prefix="parser-examples-"
    ) as directory:
        root = Path(directory)
        args = [str(exe), "-I", str(PARSER / "samples.py"), str(root)]
        if legacy:
            args.append("--legacy")
        subprocess.run(
            args,
            cwd=REPO,
            timeout=180,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        exts = ("doc",) if legacy else ("pdf", "docx", "xlsx", "png")
        pairs = [
            ("合成核对." + ext, (root / ("example." + ext)).read_bytes())
            for ext in exts
        ]
        if not legacy:
            pairs.append(
                ("合成微信.json", (PARSER / "wechat-example.json").read_bytes())
            )
        return pairs


def submit_and_process(accounts, runtime, monkeypatch, files):
    b, _, root, body, _ = receive(accounts, runtime, monkeypatch, files=files)
    batch = start(b, root, body)
    for _attempt in range(len(files) + 4):
        if not parse_jobs.process_one(runtime):
            break
    by_ext = {}
    for run in batch["runs"]:
        detail = info(b, root + "/runs/" + run["id"])
        ext = detail["name"].rsplit(".", 1)[1]
        assert detail["status"] == "SUCCEEDED", (
            ext,
            detail["status"],
            detail["issues"],
        )
        assert detail["units"] and detail["item_id"] == run["item_id"]
        assert str(detail["actual_cost"]) == "0"
        by_ext[ext] = detail
    assert len(by_ext) == len(files)
    with runtime.db.connect() as db:
        assert (
            db.scalar(text("SELECT count(*) FROM invocation_log WHERE mode<>'local'"))
            == 0
        )
    return by_ext


def check_word(result):
    assert {u["text"] for u in result["units"]} == {
        "还款安排",
        "收款金额200000元",
        "2025-04-03",
    }
    cell = next(u for u in result["units"] if u["text"] == "2025-04-03")
    if result["ext"] == "doc" and "row" not in cell["location"]:
        # LibreOffice may flatten a one-cell borderless table during Word 97
        # conversion. Verify the converted position and the explicit warning.
        assert cell["location"]["paragraph"] == 3
        assert any(i["code"] == "DOC_MAPPING" for i in result["issues"])
    else:
        assert cell["location"]["row"] == cell["location"]["column"] == 1
    assert "page" not in cell["location"]


def test_document_round_trip(local_documents, accounts, runtime, monkeypatch):
    files = examples(local_documents, False)
    results = submit_and_process(accounts, runtime, monkeypatch, files)
    check_word(results["docx"])
    assert {u["location"]["page"]: u["text"] for u in results["pdf"]["units"]} == {
        1: "借款合同",
        2: "还款安排",
    }
    transaction = next(
        u for u in results["xlsx"]["units"] if u["kind"] == "TRANSACTION"
    )
    assert transaction["location"]["range"] == "A2:I2"
    assert transaction["quality"]["fields"]["account"]["raw"] == "000123"
    screenshot = results["png"]["units"]
    assert any(
        u["kind"] == "MESSAGE" and "200000" in u["text"] and u["location"]["page"] == 1
        for u in screenshot
    )
    assert {u["location"]["message_id"] for u in results["json"]["units"]} == {
        "a1",
        "a2",
        "a4",
    }


def test_doc_round_trip(local_documents, accounts, runtime, monkeypatch):
    if not (REPO / ".local" / "parser-office" / "program" / "soffice.com").is_file():
        pytest.skip("需准备隔离的 LibreOffice")
    files = examples(local_documents, True)
    result = submit_and_process(accounts, runtime, monkeypatch, files)["doc"]
    check_word(result)
    assert all(u["quality"]["method"] == "CONVERTED" for u in result["units"])


def test_continuous_wechat_chat(local_documents, accounts, runtime, monkeypatch):
    """AT-89 同一合成会话，两张连续截图与乱序导出。运行本地 OCR 和关联流程。"""
    lines = [
        ("outgoing", "明天还你200000元"),
        ("incoming", "请按时付款"),
        ("incoming", "语音"),
        ("outgoing", "收到后会告诉你"),
    ]
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 46)

    def screenshot(messages):
        image = Image.new("RGB", (930, 180 + 170 * len(messages)), "#F0F0F0")
        draw = ImageDraw.Draw(image)
        draw.text((400, 52), "10:30", fill="#606060", font=font)
        for i, (direction, label) in enumerate(messages):
            x = 310 if direction == "outgoing" else 85
            y = 145 + i * 170
            color = (149, 236, 105) if direction == "outgoing" else "white"
            draw.rounded_rectangle((x, y, x + 530, y + 105), radius=12, fill=color)
            draw.text((x + 25, y + 20), label, fill="black", font=font)
        buf = io.BytesIO()
        image.save(buf, "PNG")
        return buf.getvalue()

    # 倒序收件，避免以文件传入顺序代替相同方向、相同原话的首尾重叠。
    files = [
        ("后图.png", screenshot(lines[1:])),
        ("前图.png", screenshot(lines[:2])),
        ("收款说明.txt", "模拟收款说明".encode()),
    ]
    lead, assistant, root, body, items = receive(accounts, runtime, monkeypatch, files)
    attachment = items[2].rsplit("/", 1)[1]
    messages = []
    for i, (direction, label) in enumerate([*lines, ("incoming", "文件")], 1):
        kind = {"语音": "audio", "文件": "file"}.get(label, "text")
        messages.append(
            {
                "id": f"m{i}",
                "order": i,
                "direction": direction,
                "sender": "甲" if direction == "incoming" else "乙",
                "time": "2026-01-01 10:30",
                "type": kind,
                "text": label if kind == "text" else "",
                "attachments": [attachment] if kind == "file" else [],
            }
        )
    chat = {
        "version": "caseaxis.wechat.v1",
        "conversation": "合成还款会话",
        "messages": messages[::-1],
    }
    export = [("同源导出.json", json.dumps(chat, ensure_ascii=False).encode())]
    case = root.removesuffix("/parsing")
    path, (item,) = prepared(assistant, case, manifest(lead, export), export)
    submit(assistant, path)
    assert worker.process_one(runtime)
    doc = row(lead, item)
    assert doc["state"] == "ACCEPTED"
    post(
        lead,
        item + "/source-check",
        {
            "file_version_id": doc["file_version_id"],
            "reason": "同一合成会话",
            "decision": "CHECKED",
        },
        doc["revision"],
    )
    options = info(lead, root + "/options")["items"]
    body["items"] = [
        {k: r[k] for k in body["items"][0]}
        for r in options
        if r["item_id"] != attachment
    ]
    batch = start(lead, root, body)
    assert len(batch["runs"]) == 3
    for _ in batch["runs"]:
        assert parse_jobs.process_one(runtime)
    records = [info(lead, root + "/runs/" + run["id"]) for run in batch["runs"]]
    assert all(r["status"] == "SUCCEEDED" for r in records)
    by_name = {r["name"]: r for r in records}
    first, last, data = [
        by_name[name] for name in ("前图.png", "后图.png", "同源导出.json")
    ]

    def check_image(r, expected):
        units = [u for u in r["units"] if u["kind"] == "MESSAGE"]
        assert [(u["quality"]["direction"], u["text"]) for u in units] == expected
        for order, u in enumerate(units, 1):
            loc = u["location"]
            assert loc["type"] == "page" and loc["page"] == 1 and loc["order"] == order
            assert 0 <= loc["x"] < loc["x"] + loc["w"] <= 1
            assert 0 <= loc["y"] < loc["y"] + loc["h"] <= 1
            assert u["quality"]["recorded_time"] == "10:30"
        return units

    left = check_image(first, lines[:2])
    right = check_image(last, lines[1:])
    assert left[-1]["location"]["y"] > right[0]["location"]["y"]
    overlap = [left[-1]["id"], right[0]["id"]]
    assert [
        r["unit_ids"] for r in first["relations"] if r["kind"] == "CHAT_SEQUENCE"
    ] == [overlap]
    assert any(
        r["kind"] == "CHAT_OVERLAP" and set(r["unit_ids"]) == set(overlap)
        for r in first["relations"]
    )
    assert right[1]["quality"]["message_type"] == "missing_attachment"
    (missing,) = [i for i in last["issues"] if i["code"] == "CHAT_MISSING"]
    for field in ("type", "page", "order", "x", "y", "w", "h"):
        assert missing["location"][field] == right[1]["location"][field]
    assert not any(u["kind"] == "TRANSCRIPT" for r in records for u in r["units"])

    units = data["units"]
    assert [u["location"]["order"] for u in units] == list(range(1, 6))
    for u, message in zip(units, messages, strict=True):
        loc, checks = u["location"], u["quality"]
        assert (
            loc["conversation"] == chat["conversation"]
            and loc["message_id"] == message["id"]
        )
        assert (
            checks["sender"] == message["sender"]
            and checks["direction"] == message["direction"]
        )
        assert checks["recorded_time"] == message["time"]
        assert u["text"] == (message["text"] or message["type"])
    assert (
        units[2]["location"]["field"] == "type"
        and units[2]["quality"]["attachments"] == []
    )
    assert [
        i["location"]["message_id"]
        for i in data["issues"]
        if i["code"] == "CHAT_MISSING"
    ] == ["m3"]
    assert units[4]["quality"]["attachments"] == [attachment]
    receipt = info(lead, case + "/organization/items/" + attachment)
    assert receipt["original_name"] == "收款说明.txt"
    matches = [
        set(r["unit_ids"]) for r in data["relations"] if r["kind"] == "CHAT_OVERLAP"
    ]
    for image, msg in [
        (left[0], units[0]),
        (left[1], units[1]),
        (right[0], units[1]),
        (right[2], units[3]),
    ]:
        assert {image["id"], msg["id"]} in matches
