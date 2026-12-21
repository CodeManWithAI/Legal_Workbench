"""用实际收件、业务租约和结果库，注入指定页故障并验证重投。"""

import io

import pytest
from caseaxis import ai_dispatch, parse_formats, parse_jobs
from caseaxis.protocol import Problem
from sqlalchemy import text

from tests.test_intake_flow import info, post
from tests.test_intake_originals import row
from tests.test_parsing import receive, start


def test_page_53(accounts, runtime, monkeypatch):
    from reportlab.pdfgen import canvas

    pdf = io.BytesIO()
    page = canvas.Canvas(pdf)
    for number in range(1, 101):
        page.drawString(60, 650, f"Loan payment record {number}")
        page.showPage()
    page.save()
    b, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [("loan.pdf", pdf.getvalue())]
    )
    out = start(b, root, body)
    run = out["runs"][0]["id"]
    url = root + "/runs/" + run
    ids = [str(n) for n in range(1, 101)]

    def complete(part, fail=False):
        lease = parse_jobs.claim(runtime)
        assert lease
        with runtime.db.begin() as db:
            _item, actual, timeout, _ = parse_jobs.begin(db, lease)
            assert actual == part and timeout == 90
        result = (
            {"parts": ids}
            if part == "probe"
            else {
                "units": [
                    {
                        "text": f"Loan payment record {part}",
                        "kind": "TEXT",
                        "location": {
                            "type": "page",
                            "page": int(part),
                            "x": 0.1,
                            "y": 0.4,
                            "w": 0.6,
                            "h": 0.2,
                        },
                    }
                ]
            }
        )
        with runtime.db.begin() as db:
            if part == "1":
                with pytest.raises(RuntimeError), db.begin_nested():
                    assert parse_jobs.finish(db, lease, result)
                    raise RuntimeError("注入提交前中断")
            assert parse_jobs.finish(
                db, lease, None if fail else result, "TIMEOUT" if fail else None
            )
            assert not parse_jobs.finish(db, lease, result)

    complete("probe")
    for part in ids[:53]:
        complete(part, part == "53")
    # 同优先级的重试沿用原就绪时间。
    complete("53", True)
    complete("53", True)
    for part in ids[53:]:
        complete(part)
    r = info(b, url)
    assert (
        r["status"] == "PARTIAL_SUCCESS"
        and r["failed_parts"] == ["53"]
        and len(r["units"]) == 99
    )
    post(b, url + "/retry", {"parts": ["53"]}, r["revision"])
    complete("53")
    r = info(b, url)
    assert r["status"] == "SUCCEEDED" and not r["failed_parts"]
    assert len(r["units"]) == 100 and not r["issues"]
    with runtime.db.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM work_attempt")) == 104
        assert (
            db.scalar(text("SELECT count(*) FROM work_unit WHERE active_attempt_no>1"))
            == 1
        )
        assert (
            db.scalar(text("SELECT count(*) FROM usage_entry WHERE meter='pages'"))
            == 100
        )
        assert not ai_dispatch.recover(db)


def test_range(accounts, runtime, monkeypatch):
    from wave import open as waveopen

    buf = io.BytesIO()
    with waveopen(buf, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        f.writeframes(bytes(32000))
    raw = buf.getvalue()
    if not (parse_formats.TOOLS / "ffmpeg.exe").exists():
        pytest.skip("需要本地媒体工具")
    b, a, root, body, items = receive(
        accounts, runtime, monkeypatch, [("静音.wav", raw)]
    )
    url = root + "/items/" + body["items"][0]["item_id"] + "/media"
    assert a.client.get(url).status_code == 403

    def read(span):
        return b.client.get(url, headers={"Range": span})

    assert read("bytes=2-21").content == raw[2:22]
    assert read("bytes=-32").content == raw[-32:]
    for s in ("bytes=12-2", "bytes=0-1,3-5", "bytes=9999999-", "bytes=-0"):
        r = read(s)
        assert r.status_code == 416 and not r.content
    post(
        b,
        items[0] + "/report-misfile",
        {"reason": "模拟误传"},
        row(b, items[0])["revision"],
    )
    assert read("bytes=2-21").status_code == 404


def test_locations():
    for loc, fmt in [
        ({"type": "page", "page": 1, "x": 0, "y": 0, "w": 1.2, "h": 1}, "png"),
        ({"type": "page", "page": 2, "x": 0, "y": 0, "w": 1, "h": 1}, "jpg"),
        ({"type": "audio", "start_ms": 900, "end_ms": 2}, "mp3"),
        ({"type": "cell", "row": 4, "column": 1, "cell": "A0", "sheet": "表"}, "xlsx"),
        ({"type": "message", "message_id": "x", "order": 1}, "pdf"),
        ({"type": "text", "line": 1, "start": 0, "end": 0}, "txt"),
    ]:
        with pytest.raises(Problem):
            parse_jobs.position(loc, fmt)
