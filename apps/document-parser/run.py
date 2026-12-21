"""One stdin request, one JSON result. No paths, outbound services or file logging."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import sys
from pathlib import Path

# Python -I omits the script directory; trust only the directory of this entrypoint.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from protocol import MAX_DATA, MAX_OUTPUT, Rejected, Result, unique_object


def parse(ext, data, part="probe", attachments=()):
    if not data or len(data) > MAX_DATA:
        raise Rejected("原件为空或超出处理上限")
    out = Result()
    if ext == "pdf":
        from pages import pdf

        pdf(data, part, out)
    elif part != "probe":
        raise Rejected("片段编号无效")
    elif ext in ("jpg", "jpeg", "png"):
        from pages import picture

        picture(data, ext, out)
    elif ext in ("txt", "doc", "docx", "xlsx"):
        from native import document

        document(data, ext, out)
    elif ext == "json":
        from chat import exchange

        exchange(data, attachments, out)
    else:
        raise Rejected("当前不支持此材料格式")
    if not (out.issues or out.units or out.parts):
        out.issue("EMPTY", "未发现可定位的内容，请对照原件", "BLOCK")
    if out.units:
        from rules import annotate

        annotate(out, ext)
    return out.as_dict()


def deny_network(event, args):
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.sendto",
        "socket.bind",
    }:
        raise PermissionError("仅允许离线处理")


def main():
    os.environ.update(
        OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="2", MKL_NUM_THREADS="1"
    )
    sys.addaudithook(deny_network)
    try:
        request = sys.stdin.buffer.readline((MAX_DATA * 4 // 3) + (1 << 20))
        obj = json.loads(request.decode("utf-8"), object_pairs_hook=unique_object)
        if not isinstance(obj, dict) or set(obj) - {
            "data",
            "ext",
            "part",
            "attachments",
        }:
            raise Rejected("请求格式无效")
        with contextlib.redirect_stdout(sys.stderr):
            result = parse(
                obj["ext"],
                base64.b64decode(obj["data"], validate=True),
                obj.get("part", "probe"),
                obj.get("attachments", []),
            )
        raw = json.dumps(
            result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
        if len(raw) > MAX_OUTPUT or b"\\u0000" in raw:
            raise Rejected("解析结果过大或含有无法保存的字符，请分件核对")
    except Exception as exc:  # noqa: BLE001 - avoid leaking library diagnostics or source text
        out = Result()
        out.issue(
            "INPUT_INVALID" if isinstance(exc, Rejected) else "PARSE_FAILED",
            str(exc)
            if isinstance(exc, Rejected)
            else "原件解析未完成，请核对格式或补录",
            "BLOCK",
        )
        raw = json.dumps(out.as_dict(), ensure_ascii=False).encode()
    sys.stdout.buffer.write(raw + b"\n")


if __name__ == "__main__":
    main()
