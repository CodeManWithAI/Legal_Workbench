"""手工性能探针，独立库真实解析百页原生文字 PDF，每页一段。"""

import io
from time import perf_counter

from caseaxis import parse_jobs, retrieval_index
from caseaxis.retrieval_vector import Store
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from database.migrate import migrate
from tests.test_intake_flow import data, info
from tests.test_parsing import receive, start


def document():
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    buf = io.BytesIO()
    doc = Canvas(buf, invariant=1)
    for page in range(1, 101):
        doc.setFont("STSong-Light", 14)
        sentence = {
            2: "借条载明本金50万元，约定分批出借。",
            46: "银行回单显示对方收到450000元。",
            93: "对方回复余款未交。",
        }.get(page, "会议通知，拟于下月召开项目协调会议。")
        doc.drawString(42, 660, f"合成材料第{page}页 {sentence}")
        doc.showPage()
    doc.save()
    return buf.getvalue()


def test_native_pdf(accounts, space, runtime, monkeypatch):
    name, _ = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "v13_retrieval")
    store = Store(name)
    store.ensure()
    try:
        files = [("合成百页.pdf", document())]
        t0 = perf_counter()
        lead, _, root, body, _ = receive(accounts, runtime, monkeypatch, files)
        batch = start(lead, root, body)
        count = 0
        while parse_jobs.process_one(runtime):
            count += 1
            if count % 25 == 0:
                print("processed", count, flush=True)
            assert count < 310
        t1 = perf_counter()
        assert retrieval_index.process_one(runtime)
        base = root.removesuffix("/parsing") + "/organization/retrieval/"
        status = info(lead, base + "status?layer=review")
        t2 = perf_counter()
        print(
            "intake_parse",
            round(t1 - t0, 3),
            "index_status",
            round(t2 - t1, 3),
            "total",
            round(t2 - t0, 3),
            "eligible",
            status["eligible"],
            "ready",
            status["ready"],
            flush=True,
        )
        assert status["ready"] == status["eligible"] == 100
        run = info(lead, root + "/runs/" + batch["runs"][0]["id"])
        sources = {u["id"]: u for u in run["units"]}
        result = data(
            lead.client.post(
                base + "review", headers=lead.headers, json={"q": "借款是否实际交付"}
            )
        )
        top = result["rows"][:20]
        pages = {r["location"]["page"] for r in top}
        print(
            "target_pages",
            len(pages & {2, 46, 93}),
            "query_ms",
            result["elapsed_ms"],
            "top",
            len(top),
            flush=True,
        )
        for hit in top:
            actual = info(lead, base + "review-source/" + hit["id"])
            assert actual["location"] == sources[hit["id"]]["location"]
            assert actual["quote"] == sources[hit["id"]]["text"]
    finally:
        store.call("collections/drop")
