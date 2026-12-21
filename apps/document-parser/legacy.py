"""Strict Word 97-2003 conversion in a per-request disposable LibreOffice profile."""

from __future__ import annotations

import io
import os
import struct
import subprocess
import tempfile
from pathlib import Path

import olefile
from protocol import MAX_DATA, MAX_UNITS, Rejected


def contiguous_text(data):
    """Read only the simple UTF-16 main story, never deleted or non-body streams."""
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        stream = ole.openstream("WordDocument").read()
    if len(stream) < 80 or struct.unpack_from("<H", stream, 32)[0] != 14:
        return None
    if struct.unpack_from("<H", stream, 62)[0] != 22:
        return None
    first, last = struct.unpack_from("<II", stream, 24)
    chars = struct.unpack_from("<I", stream, 76)[0]
    if not 0 < first < last <= len(stream) or last - first != chars * 2:
        return None
    try:
        return stream[first:last].decode("utf-16-le")
    except UnicodeDecodeError:
        return None


def align_legacy(original, result):
    """Recover cell separators lost by the DOC to DOCX filter.

    A contiguous Word main story uses U+0007 for cell and row marks.
    Retain the conversion when the complete paragraphs do not align, on
    missing cells, non-rectangular tables or complex piece tables.
    """
    if any(u["kind"] == "CELL" for u in result.units):
        return
    story = contiguous_text(original)
    if not story or "\x07" not in story:
        return
    blocks = story.rstrip("\r").split("\r")
    if len(blocks) != len(result.units) or any(
        block.replace("\x07", "") != u["text"]
        for block, u in zip(blocks, result.units, strict=True)
    ):
        return
    aligned = []
    table = 0
    offset = 0
    for block, unit in zip(blocks, result.units, strict=True):
        if "\x07" not in block:
            aligned.append(unit)
            offset += len(block) + 1
            continue
        if not block.endswith("\x07\x07") or "\x07\x07\x07" in block:
            return
        rows = [row.split("\x07") for row in block[:-2].split("\x07\x07")]
        if not all(
            len(row) == len(rows[0]) and all(val.strip() for val in row) for row in rows
        ):
            return
        table += 1
        converted = unit["location"]
        start = 0
        for rn, row in enumerate(rows, 1):
            for col, text in enumerate(row, 1):
                if len(aligned) >= MAX_UNITS:
                    return
                loc = {
                    "type": "paragraph",
                    "block": converted["block"],
                    "path": converted["path"],
                    "table": table,
                    "row": rn,
                    "column": col,
                    "span": 1,
                    "start": 0,
                    "end": len(text),
                    "story_start": offset,
                    "story_end": offset + len(text),
                    "converted_paragraph": converted["paragraph"],
                    "converted_start": start,
                    "converted_end": start + len(text),
                }
                aligned.append(
                    {
                        "kind": "CELL",
                        "text": text,
                        "location": loc,
                        "quality": dict(unit["quality"], mapping="original_cell_marks"),
                        "candidates": [],
                    }
                )
                offset += len(text) + 1
                start += len(text)
            offset += 1
        offset += 1
    if len(aligned) <= MAX_UNITS:
        result.units = aligned


ROOT = Path(__file__).resolve().parents[2]
OFFICE = ROOT / ".local" / "parser-office" / "program" / "soffice.com"
VERSION = "LibreOffice 26.8.3"
# The office process also runs under the caller's offline execution policy.
PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
<prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop>
</item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update">
<prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Jobs/Jobs/org.openoffice.Office.Jobs:Job['UpdateCheck']/Arguments">
<prop oor:name="AutoCheckEnabled" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


def check_doc(data):
    if not data.startswith(olefile.MAGIC):
        raise Rejected("旧版 Word 文件结构不正确")
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        if not ole.exists("WordDocument"):
            raise Rejected("旧版 Word 主文档缺失")
        names = {s.lower() for full in ole.listdir() for s in full}
        if names.intersection(
            {
                "vba",
                "macros",
                "objectpool",
                "_vba_project",
                "ole10native",
                "encryptedpackage",
            }
        ):
            raise Rejected("旧版 Word 含有宏、加密或嵌入对象")
        fib = ole.openstream("WordDocument").read(32)
        if (
            len(fib) != 32
            or fib[:2] != b"\xec\xa5"
            or int.from_bytes(fib[10:12], "little") & 0x8100
        ):
            raise Rejected("旧版 Word 格式异常或已加密")
        flattened = data.replace(b"\x00", b"").upper()
        if any(
            e in flattened
            for e in (
                b"INCLUDEPICTURE",
                b"INCLUDETEXT",
                b"DDEAUTO",
                b"HYPERLINK",
                b" LINK ",
                b"FILE://",
                b"DDE ",
                b"HTTP://",
                b"HTTPS://",
            )
        ):
            raise Rejected("旧版 Word 含外部引用，请在隔离环境另存为无外链副本")


def office_command(root, source, format_name):
    if not OFFICE.is_file():
        raise Rejected("暂未安装旧版文档转换组件，请保留原件或补交 DOCX")
    profile = root / "profile"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(
        PROFILE, encoding="utf-8"
    )
    env = {
        key: os.environ[key]
        for key in ("SystemRoot", "WINDIR", "PATH", "COMSPEC", "ProgramFiles")
        if key in os.environ
    }
    env.update(
        {
            name: str(root)
            for name in (
                "TEMP",
                "TMP",
                "HOME",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
            )
        }
    )
    env.update(SAL_DISABLE_OPENCL="1", SAL_DISABLE_SKIA="1", SAL_USE_VCLPLUGIN="svp")
    args = [
        str(OFFICE),
        "-env:UserInstallation=" + profile.as_uri(),
        "--headless",
        "--nologo",
        "--nodefault",
        "--nolockcheck",
        "--norestore",
        "--convert-to",
        format_name,
        "--outdir",
        str(root),
        str(source),
    ]
    try:
        proc = subprocess.run(
            args,
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=150,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise Rejected("旧版文档转换超时或服务不可用，请补录") from exc
    if proc.returncode:
        raise Rejected("旧版文档转换失败，请核对原件")


def convert(data):
    check_doc(data)
    with tempfile.TemporaryDirectory(prefix="caseaxis-doc-") as directory:
        path = Path(directory).resolve()
        source = path / "input.doc"
        source.write_bytes(data)
        office_command(path, source, "docx:Office Open XML Text")
        target = path / "input.docx"
        if (
            not target.is_file()
            or target.is_symlink()
            or target.stat().st_size > MAX_DATA
        ):
            raise Rejected("转换结果不可用，请对照原件核查")
        return target.read_bytes(), VERSION
