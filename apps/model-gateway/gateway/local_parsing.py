"""一条受限匿名管道对应一个业务分片。本地执行器不导入任何云端适配器。"""

import base64
import hashlib
import io
import json
import runpy
import sys
import time
from pathlib import Path
from uuid import UUID

APPS = Path(__file__).resolve().parents[2]
DOC = {"pdf", "png", "jpg", "jpeg", "doc", "docx", "xlsx", "txt", "json"}
MEDIA = {"wav", "mp3", "m4a", "mp4"}


def check(envelope, payload):
    if set(envelope) != {
        "purpose",
        "lease",
        "source",
        "level",
        "part",
        "ext",
        "digest",
        "expires",
        "budget",
        "local_only",
    }:
        raise ValueError("INVALID_SCOPE")
    if (
        envelope["purpose"] != "PARSING"
        or envelope["local_only"] is not True
        or envelope["budget"] != "0"
    ):
        raise ValueError("NOT_LOCAL")
    if envelope["level"] not in ("L1", "L2", "L3", "UNKNOWN"):
        raise ValueError("UNKNOWN_SCOPE")
    if not time.time() < envelope["expires"] <= time.time() + 50:
        raise ValueError("EXPIRED")
    for key in ("lease", "source"):
        UUID(envelope[key])
    if set(payload) != {"data", "part", "ext", "attachments"}:
        raise ValueError("BAD_FIELDS")
    ext = payload["ext"]
    if ext not in DOC | MEDIA or ext != envelope["ext"] or payload["part"] != envelope["part"]:
        raise ValueError("SCOPE_MISMATCH")
    if (
        not payload["part"]
        or len(payload["part"]) > 120
        or not isinstance(payload["attachments"], list)
    ):
        raise ValueError("BAD_POSITION")
    for key in payload["attachments"]:
        UUID(key)
    raw = base64.b64decode(payload["data"], validate=True)
    if not 0 < len(raw) <= 32 * 1024**2 or hashlib.sha256(raw).hexdigest() != envelope["digest"]:
        raise ValueError("INPUT_CHANGED")
    return APPS / ("media-parser" if ext in MEDIA else "document-parser") / "run.py"


def offline(event, _args):
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.sendto",
        "socket.bind",
    }:
        raise PermissionError("OFFLINE_ONLY")


def main():
    sys.addaudithook(offline)
    meta = json.loads(sys.stdin.buffer.readline(4096))
    data = sys.stdin.buffer.readline(46 * 1024**2)
    if not data.endswith(b"\n") or sys.stdin.buffer.read(1):
        raise ValueError("INVALID_INPUT")
    script = check(meta, json.loads(data))
    sys.stdin = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
