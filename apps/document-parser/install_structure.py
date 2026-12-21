"""One-time acquisition of the pinned public PP-Structure table model."""

from __future__ import annotations

import hashlib
import urllib.request
from pathlib import Path

DEST = (
    Path(__file__).resolve().parents[2]
    / ".local"
    / "parser-structure"
    / "ppstructure-zh.onnx"
)
DIGEST = "ddfc6c97ee4db2a5e9de4de8b6a14508a39d42d228503219fdfebfac364885e3"
URL = "https://www.modelscope.cn/models/RapidAI/RapidTable/resolve/v2.0.0/ch_ppstructure_mobile_v2_SLANet.onnx"


def valid():
    return DEST.is_file() and hashlib.sha256(DEST.read_bytes()).hexdigest() == DIGEST


def main():
    if valid():
        print("PP-Structure 中文模型已就绪")
        return
    with urllib.request.urlopen(URL, timeout=60) as response:
        blob = response.read(8 << 20)
    if hashlib.sha256(blob).hexdigest() != DIGEST:
        raise SystemExit("模型文件摘要与锁定值不符")
    DEST.parent.mkdir(exist_ok=True, parents=True)
    temporary = DEST.with_suffix(".part")
    temporary.write_bytes(blob)
    temporary.replace(DEST)
    print("PP-Structure 中文模型已校验")


if __name__ == "__main__":
    main()
