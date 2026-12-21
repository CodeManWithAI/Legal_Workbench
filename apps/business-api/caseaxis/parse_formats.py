"""新格式须先通过桌面防护，再检查实际结构。仅本机离线解码。"""

import io
import json
import math
import os
import subprocess
from pathlib import Path
from zipfile import ZipFile

import olefile
from defusedxml import ElementTree as ET
from sqlalchemy import text

from .runtime import CFG, ROOT

LEGACY = ("pdf", "jpeg", "jpg", "png")
AUDIO = {"wav": {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_u8"}, "mp3": {"mp3"}, "m4a": {"aac"}}
MEDIA = (*AUDIO, "mp4")
FORMATS = (*LEGACY, "docx", "doc", "xlsx", "txt", "json", *MEDIA)
TOOLS = ROOT / ".local/media-tools"


def enabled(rt):
    configured = os.getenv("CASEAXIS_PARSING", CFG.get("CASEAXIS_PARSING"))
    name = rt.db.url.database
    if name in ("caseaxis_test_ai_lab", "caseaxis_test_ai_probe", "caseaxis_test_ai_check"):
        return False
    return configured == "1" if configured is not None else name.startswith("caseaxis_test_")


def ready(op):
    return enabled(op.ctx.rt) and bool(
        op.db.scalar(text("SELECT to_regclass('public.parse_input') IS NOT NULL"))
    )


def executor(ext):
    kind = "media" if ext in MEDIA else "parser"
    return (
        ROOT / f".local/{kind}-venv/Scripts/python.exe",
        ROOT / "apps" / ("media-parser" if kind == "media" else "document-parser") / "run.py",
    )


def options(op):
    active = ready(op)
    formats = FORMATS if active else LEGACY
    details = {}
    for ext in formats:
        can_check = ext not in MEDIA or all(
            (TOOLS / x).is_file() for x in ("ffprobe.exe", "ffmpeg.exe")
        )
        can_parse = active and can_check and all(x.is_file() for x in executor(ext))
        details[ext] = {
            "check": can_check,
            "parse": can_parse,
            "note": "检查工具未就绪"
            if not can_check
            else "自动解析暂不可用"
            if not can_parse
            else "最长 60 分钟，单音轨"
            if ext in AUDIO
            else "最长 10 分钟，单视频，最多一条音轨"
            if ext == "mp4"
            else "仅案轴微信交换格式"
            if ext == "json"
            else "",
        }
    return {"formats": formats, "format_details": details, "parsing_enabled": active}


def office(body, ext):
    if body.startswith(olefile.MAGIC):
        with olefile.OleFileIO(io.BytesIO(body)) as f:
            streams = {k.casefold() for p in f.listdir() for k in p}
            if streams.intersection({"encryptedpackage", "encryptioninfo"}):
                return "ENCRYPTED"
            if ext != "doc" or not f.exists("WordDocument"):
                return "FORMAT_RISK"
            if streams.intersection({"vba", "macros", "objectpool", "_vba_project", "ole10native"}):
                return "ACTIVE_CONTENT"
            fib = f.openstream("WordDocument").read(32)
            if len(fib) < 32 or fib[:2] != b"\xec\xa5":
                return "FORMAT_RISK"
            if int.from_bytes(fib[10:12], "little") & 0x8100:
                return "ENCRYPTED"
        return
    if ext == "doc" or not body.startswith(b"PK\x03\x04"):
        return "FORMAT_RISK"
    path, mime = (
        ("word/document.xml", "wordprocessingml.document")
        if ext == "docx"
        else ("xl/workbook.xml", "spreadsheetml.sheet")
    )
    with ZipFile(io.BytesIO(body)) as f:
        files = f.infolist()
        names = {v.filename.casefold() for v in files}
        if (
            len(files) > 4096
            or len(names) != len(files)
            or not {path, "[content_types].xml", "_rels/.rels"} <= names
            or sum(v.file_size for v in files) > 128 * 1024 * 1024
        ):
            return "FORMAT_RISK"
        for v in files:
            name = v.filename.casefold()
            if v.flag_bits & 1:
                return "ENCRYPTED"
            if (
                name.startswith("/")
                or ".." in name.split("/")
                or "\\" in name
                or ":" in name
                or any(
                    x in name
                    for x in (
                        "vbaproject",
                        "activex/",
                        "embeddings/",
                        "externallinks/",
                        "macrosheets/",
                        "connections.xml",
                    )
                )
                or v.file_size > 32 * 1024 * 1024
                or v.file_size > max(1024 * 1024, v.compress_size * 250)
            ):
                return "ACTIVE_CONTENT"
            raw = f.read(v)
            if raw.startswith((b"PK\x03\x04", olefile.MAGIC)):
                return "ACTIVE_CONTENT"
            if name.endswith((".xml", ".rels")):
                if name == "[content_types].xml" and (
                    mime.encode() + b".main+xml" not in raw or b"macroenabled" in raw.lower()
                ):
                    return "FORMAT_RISK"
                for _, node in ET.iterparse(io.BytesIO(raw), forbid_dtd=True):
                    attrs = node.attrib
                    if (
                        attrs.get("TargetMode", "").lower() == "external"
                        or name.endswith(".rels")
                        and (
                            ":" in attrs.get("Target", "")
                            or attrs.get("Target", "").startswith(("//", "\\"))
                        )
                        or node.tag.endswith(("}instrText", "}fldSimple"))
                        and any(
                            x in ((node.text or "") + " ".join(attrs.values())).upper()
                            for x in ("DDE", "INCLUDE", "LINK ")
                        )
                    ):
                        return "ACTIVE_CONTENT"
                    node.clear()


def decode(body, ext):
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(dir=ROOT / ".local") as directory:
        path = Path(directory) / ("input." + ext)
        path.write_bytes(body)
        return probe(path, ext, body)


def probe(path, ext, body):
    def tool(name, opts):
        exe = TOOLS / (name + ".exe")
        if not exe.is_file():
            raise FileNotFoundError
        return subprocess.run(
            [
                str(exe),
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                {"m4a": "mov", "mp4": "mov"}.get(ext, ext),
                *opts,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=60,
            check=True,
        ).stdout

    # MP4 的元数据可能位于文件尾部，使用可寻址的本机临时输入。
    if ext in ("mp4", "m4a") and body[4:8] != b"ftyp":
        return "FORMAT_RISK"
    report = json.loads(
        tool("ffprobe", ["-show_streams", "-show_format", "-of", "json", "-i", str(path)])
    )
    streams = report["streams"]
    video = [x for x in streams if x["codec_type"] == "video"]
    audio = [x for x in streams if x["codec_type"] == "audio"]
    if (
        len(streams) != len(video) + len(audio)
        or len(video) != int(ext == "mp4")
        or len(audio) > 1
        or not streams
    ):
        return "FORMAT_RISK"
    if video and (
        video[0]["codec_name"] != "h264"
        or not 0 < video[0]["width"] * video[0]["height"] <= 3840 * 2160
    ):
        return "FORMAT_RISK"
    if audio and (
        audio[0]["codec_name"] not in AUDIO.get(ext, {"aac"}) or not 0 < audio[0]["channels"] <= 2
    ):
        return "FORMAT_RISK"
    seconds = float(report["format"].get("duration", 0))
    limit = 600 if video else 3600
    if not math.isfinite(seconds) or not 0 < seconds <= limit:
        return "FORMAT_RISK"
    tool(
        "ffmpeg",
        [
            "-xerror",
            "-threads",
            "2",
            "-i",
            str(path),
            "-map",
            "0",
            "-t",
            str(limit + 1),
            "-f",
            "null",
            "-",
        ],
    )


def check(body, ext):
    if ext in ("docx", "doc", "xlsx"):
        return office(body, ext)
    if ext in MEDIA:
        return decode(body, ext)
    if ext not in ("txt", "json") or b"\x00" in body or body.startswith((b"%PDF-", b"PK\x03\x04")):
        return "FORMAT_RISK"
    content = body.decode("utf-8-sig")
    if not content.strip():
        return "FORMAT_RISK"
    if ext == "json":
        obj = json.loads(content)
        if (
            not isinstance(obj, dict)
            or not isinstance(obj.get("version"), str)
            or not isinstance(obj.get("messages"), list)
        ):
            return "FORMAT_RISK"
