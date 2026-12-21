"""仅执行本机离线检查。任何检查不可用均保持待核。"""

import io
import json
import os
import subprocess
import tempfile
import warnings
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from . import parse_formats
from .runtime import ROOT

PENDING = ("SECURITY_CHECK", "SCANNER_UNAVAILABLE")


def defender(file):
    exe = (
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Windows Defender"
        / "MpCmdRun.exe"
    )
    if not exe.is_file():
        return PENDING
    power = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        (
            "$ErrorActionPreference='Stop'; $s=Get-MpComputerStatus; $p=Get-MpPreference; "
            "@($s.AntivirusEnabled,$s.AMServiceEnabled,$s.AntivirusSignatureAge,[int]$p.MAPSReporting) | ConvertTo-Json -Compress"
        ),
    ]
    opts = {
        "capture_output": True,
        "timeout": 45,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }
    try:
        state = json.loads(subprocess.run(power, check=True, **opts).stdout)
        if (
            state[:2] != [True, True]
            or not isinstance(state[2], int)
            or state[2] > 7
            or state[3] != 0
        ):
            return PENDING
        r = subprocess.run(
            [str(exe), "-Scan", "-ScanType", "3", "-File", str(file)], check=False, **opts
        )
        if r.returncode == 2 or not file.is_file():
            return "QUARANTINED", "SCAN_RISK"
        if r.returncode != 0:
            return PENDING
        return "ACCEPTED", None
    except (ValueError, OSError, subprocess.SubprocessError):
        return PENDING


def structure(body, ext):
    if ext in ("png", "jpg", "jpeg"):
        kind = "PNG" if ext == "png" else "JPEG"
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(body), formats=["JPEG", "PNG"]) as img:
                if (
                    img.format != kind
                    or img.width * img.height > 25_000_000
                    or getattr(img, "n_frames", 1) != 1
                ):
                    return "FORMAT_RISK"
                img.verify()
            with Image.open(io.BytesIO(body)) as img:
                img.load()
        if (
            kind == "PNG"
            and not body.endswith(b"IEND\xaeB\x60\x82")
            or kind == "JPEG"
            and not body.endswith(b"\xff\xd9")
        ):
            return "EXTRA_DATA"
    elif ext == "pdf":
        if not body.startswith(b"%PDF-") or not body.rstrip().endswith(b"%%EOF"):
            return "FORMAT_RISK"
        pdf = PdfReader(io.BytesIO(body), strict=True)
        if pdf.is_encrypted:
            return "ENCRYPTED"
        if not 0 < len(pdf.pages) <= 300:
            return "PDF_LIMIT"
        visited = set()

        def inspect(node):
            from pypdf.generic import IndirectObject

            if isinstance(node, IndirectObject):
                if node.idnum in visited:
                    return False
                visited.add(node.idnum)
                node = node.get_object()
            if isinstance(node, dict):
                unsafe = {
                    "/JavaScript",
                    "/JS",
                    "/OpenAction",
                    "/AA",
                    "/Launch",
                    "/EmbeddedFiles",
                    "/XFA",
                    "/RichMedia",
                    "/AcroForm",
                    "/URI",
                    "/EF",
                    "/SubmitForm",
                }
                return bool(unsafe.intersection(node)) or any(inspect(v) for v in node.values())
            if isinstance(node, list):
                return any(inspect(v) for v in node)
            return False

        if inspect(pdf.trailer):
            return "ACTIVE_CONTENT"
    else:
        return parse_formats.check(body, ext)
    return None


def scan(body, name):
    ext = Path(name).suffix.lower().lstrip(".")
    magic = {"png": b"\x89PNG", "jpg": b"\xff\xd8", "jpeg": b"\xff\xd8", "pdf": b"%PDF-"}
    if ext not in parse_formats.FORMATS or (ext in magic and not body.startswith(magic[ext])):
        return "QUARANTINED", "FORMAT_RISK"
    try:
        with tempfile.TemporaryDirectory(dir=ROOT / ".local") as directory:
            file = Path(directory) / ("item." + ext)
            file.write_bytes(body)
            result = defender(file)
            if result[0] != "ACCEPTED":
                return result
            if file.read_bytes() != body:
                return "QUARANTINED", "SCAN_CHANGED"
    except OSError:
        return PENDING
    try:
        issue = structure(body, ext)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return PENDING
    except Exception:  # noqa: BLE001 损坏文件仅影响当前条目
        return "FAILED", "DAMAGED"
    return ("QUARANTINED", issue) if issue else ("ACCEPTED", None)
