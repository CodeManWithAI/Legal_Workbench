"""Local-only smoke measurement. Uses the actual -I protocol and synthetic data."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import psutil
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent


def run(ext, data):
    payload = json.dumps(
        {
            "ext": ext,
            "part": "probe",
            "data": base64.b64encode(data).decode(),
            "attachments": [],
        }
    )
    t = perf_counter()
    with subprocess.Popen(
        [sys.executable, "-I", str(HERE / "run.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        p = psutil.Process(proc.pid)
        peak = 0
        try:
            while True:
                try:
                    tree = [p, *p.children(recursive=True)]
                    peak = max(peak, sum(child.memory_info().rss for child in tree))
                except psutil.NoSuchProcess:
                    pass
                try:
                    data, _ = proc.communicate(
                        payload.encode() if payload else None, timeout=0.02
                    )
                    break
                except subprocess.TimeoutExpired:
                    if perf_counter() - t > 90:
                        raise
                    payload = None
        finally:
            if proc.poll() is None:
                proc.kill()
        result = json.loads(data)
        print(
            ext,
            "elapsed",
            round(perf_counter() - t, 2),
            "s, peak",
            round(peak / 2**20, 1),
            "MiB,",
            len(result["units"]),
            "units,",
            len(result["issues"]),
            "issues",
        )
        return result


if __name__ == "__main__":
    im = Image.new("RGB", (900, 160), "white")
    ImageDraw.Draw(im).text(
        (40, 50),
        "还款金额 200000 元",
        fill="black",
        font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 46),
    )
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    out = run("png", buf.getvalue())
    assert out["units"][0]["text"].replace(" ", "") == "还款金额200000元"
    assert out["units"][0]["location"]["x"] < 0.1
    out = run(
        "txt", "借款人：张某\n我没有收到50万元，更正为45万元。\n下个月转账。".encode()
    )
    terms = [c for u in out["units"] for c in u["candidates"]]
    assert {"AMOUNT", "PERSON", "NEGATION", "EVENT", "RELATIVE_DATE", "CORRECTION"} <= {
        c["kind"] for c in terms
    }
    assert [c["normalized"] for c in terms if c["kind"] == "AMOUNT"] == [
        "500000",
        "450000",
    ]
