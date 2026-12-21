"""仅使用无活动代码的合成材料。离线结构测试与本机实际扫描分开报告。"""

import io
import subprocess
from pathlib import Path
from zipfile import ZipFile

import olefile
import pytest
from caseaxis import inspection, parse_formats, worker
from sqlalchemy import text

from tests.test_intake_flow import group, info, manifest, prepared, submit
from tests.test_parsing_documents import examples

ACCEPT = ("ACCEPTED", None)
FORMAT = ("QUARANTINED", "FORMAT_RISK")
DAMAGED = ("FAILED", "DAMAGED")
ACTIVE = ("QUARANTINED", "ACTIVE_CONTENT")
ENCRYPTED = ("QUARANTINED", "ENCRYPTED")
ROOT = Path(__file__).resolve().parents[1]


def external_marker(docx):
    # 仅有声明外部关系的 XML 标记。无脚本、URL 或实际附件。
    buf = io.BytesIO(docx)
    with ZipFile(buf, mode="a") as office:
        office.writestr(
            "word/_rels/check.xml.rels",
            b'<Relationships><Relationship TargetMode="External" /></Relationships>',
        )
    return buf.getvalue()


def encrypted_flag(doc):
    # 在合成文件副本中只设置 DOC 头的加密标志，验证拒绝分支。
    buf = io.BytesIO(doc)
    with olefile.OleFileIO(buf, write_mode=True) as file:
        stream = bytearray(file.openstream("WordDocument").read())
        stream[11] |= 1
        file.write_stream("WordDocument", bytes(stream))
    return buf.getvalue()


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("正常.txt", "当事人陈述".encode(), ACCEPT),
        ("空白.txt", b" \n", FORMAT),
        ("文件.txt", b"%PDF-1.7\n", FORMAT),
        ("无效编码.txt", b"\xff\xff", DAMAGED),
        ("旧版.json", b'{"version":"unknown","messages":[]}', ACCEPT),
        ("错误结构.json", b'{"version":1}', FORMAT),
        ("缺尾.json", b'{"version":', DAMAGED),
        ("缺少容器.docx", b"text", FORMAT),
        ("缺少结构.doc", b"text", FORMAT),
        ("损坏.xlsx", b"PK\x03\x04", DAMAGED),
        ("格式错误.mp4", b"hello", FORMAT),
    ],
)
def test_structure(monkeypatch, name, data, expected):
    monkeypatch.setattr(inspection, "defender", lambda _: ACCEPT)
    assert inspection.scan(data, name) == expected


def test_inert_relationship(monkeypatch):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as office:
        office.writestr(
            "[Content_Types].xml", b'<Types Type="wordprocessingml.document.main+xml"/>'
        )
        office.writestr("_rels/.rels", b"<Relationships/>")
        office.writestr("word/document.xml", b"<Document/>")
    monkeypatch.setattr(inspection, "defender", lambda _: ACCEPT)
    assert inspection.scan(external_marker(buf.getvalue()), "关系.docx") == ACTIVE


def test_timeouts_keep_only_affected_file_pending(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("offline-check", 45)

    with monkeypatch.context() as context:
        context.setattr(subprocess, "run", timeout)
        assert inspection.scan(b"check", "合成.txt") == inspection.PENDING
    monkeypatch.setattr(inspection, "defender", lambda _: ACCEPT)
    monkeypatch.setattr(parse_formats, "decode", timeout)
    assert inspection.scan(b"wav", "音频.wav") == inspection.PENDING
    assert inspection.scan(b"note", "合成.txt") == ACCEPT


def test_offline_defender_batches(request):
    if not request.config.getoption("--live"):
        pytest.skip("通过 --live 执行 Windows Defender 离线扫描")
    exe, _ = parse_formats.executor("docx")
    folder = parse_formats.TOOLS / "fixtures"
    audio = ("speech.mp4", "speech.wav", "speech.mp3", "speech.m4a")
    assets = [
        exe,
        ROOT / ".local/parser-office/program/soffice.com",
        *(folder / n for n in audio),
    ]
    if any(not f.is_file() for f in assets):
        pytest.skip("缺少解析环境、LibreOffice 或合成媒体，请按解析器指南准备")
    accounts = request.getfixturevalue("accounts")
    runtime = request.getfixturevalue("runtime")
    docs = {Path(name).suffix: body for name, body in examples(exe, False)}
    doc = examples(exe, True)[0][1]
    batches = [
        [
            ("陈述.txt", "复核流水".encode(), ACCEPT),
            ("微信.json", docs[".json"], ACCEPT),
            ("旧版.doc", doc, ACCEPT),
            ("安排.docx", docs[".docx"], ACCEPT),
            ("交易.xlsx", docs[".xlsx"], ACCEPT),
            ("扩展名错置.xlsx", docs[".docx"], FORMAT),
            ("外部关系.docx", external_marker(docs[".docx"]), ACTIVE),
            ("缺尾.json", b'{"version":', DAMAGED),
            ("对话.wav", (folder / "speech.wav").read_bytes(), ACCEPT),
            ("会议.mp4", (folder / "speech.mp4").read_bytes(), ACCEPT),
        ],
        [
            ("录音.mp3", (folder / "speech.mp3").read_bytes(), ACCEPT),
            ("录音.m4a", (folder / "speech.m4a").read_bytes(), ACCEPT),
            ("加密标记.doc", encrypted_flag(doc), ENCRYPTED),
            ("损坏.wav", b"RIFF" + bytes(32), DAMAGED),
        ],
    ]
    lead, assistant, case, _ = group(accounts)
    for batch in batches:
        files = [(name, body) for name, body, _ in batch]
        path, _ = prepared(assistant, case, manifest(lead, files), files)
        submit(assistant, path)
        for _ in files:
            assert worker.process_one(runtime)
        rows = {r["original_name"]: r for r in info(lead, path)["items"]}
        assert len(rows) == len(batch)
        for name, _, expected in batch:
            item = rows[name]
            current = (item["state"], item.get("failure_code"))
            print(name, *current, flush=True)
            assert current == expected, (name, current, expected)
            assert bool(item.get("file_version_id")) == (expected == ACCEPT)
    with runtime.db.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM parse_input")) == 0
        assert (
            db.scalar(text("SELECT count(*) FROM case_audit WHERE action='scan'")) == 14
        )
