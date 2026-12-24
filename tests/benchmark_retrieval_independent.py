"""隔离库实测。只在明确指定本文件时运行。冻结问题与页码，禁止按结果调题。"""

import io
import json
from hashlib import sha256
from pathlib import Path
from statistics import mean
from time import perf_counter
from unicodedata import normalize

from caseaxis import parse_jobs, retrieval_index
from caseaxis.retrieval_vector import Store
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from database.migrate import migrate
from tests.test_intake_flow import data, info
from tests.test_parsing import receive, start


def frozen(filename, checksum):
    source = Path(__file__).with_name(filename).read_text(encoding="utf8")
    assert sha256(source.encode()).hexdigest() == checksum
    return source


PAGES = frozen(
    "retrieval_holdout.txt",
    "416316e739dc02265b3043e9cef01a3e9302bb466784375cd92779f18bc698ee",
).splitlines()
QUESTIONS = json.loads(
    frozen(
        "retrieval_gold.json",
        "b196f29db0036c7ec25ce55baae4485a3b193ad21c5ee5781df7ba0ddeabce34",
    )
)


def document(lines=PAGES):
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    buf = io.BytesIO()
    doc = Canvas(buf, invariant=1)
    for sentence in lines:
        doc.setFont("STSong-Light", 14)
        doc.drawString(42, 660, sentence)
        doc.showPage()
    doc.save()
    return buf.getvalue()


def index(runtime, lead, base, review=True, size=100):
    assert retrieval_index.process_one(runtime)
    while retrieval_index.process_one(runtime):
        pass
    status = info(lead, base + ("status?layer=review" if review else "status"))
    assert status["ready"] == status["eligible"] == size, status
    return perf_counter()


def clean(s):
    return "".join(normalize("NFKC", s).split())


def evaluate(lead, base, sources, review, began=None):
    # sources 将已核对的收件、版本、坐标映射回冻结页码。副本保留自己的收件和页码。
    recalls, misses, negative, checked, paths = [], {}, {}, 0, set()
    looked_up = {}
    route = "review" if review else "search"
    for number, (question, target) in enumerate(QUESTIONS.items(), 1):
        result = data(
            lead.client.post(base + route, headers=lead.headers, json={"q": question})
        )
        if number == 1 and began:
            print("intake_to_query", round(perf_counter() - began, 3), flush=True)
        assert result["eligible"] == len(sources) and result["unindexed"] == 0
        assert result["rerank"] == ("本地特征重排" if result["rows"] else "不适用")
        assert set(result["paths"]) == {"keyword", "semantic", "structured"}
        for key, state in result["paths"].items():
            assert state in ("有命中", "无命中") or (
                key == "structured" and state == "不适用"
            ), result["paths"]
            if state == "有命中":
                paths.add(key)
        ids = set()
        found = []
        for hit in result["rows"]:
            uid = hit["id"]
            if uid in ids:
                continue
            ids.add(uid)
            page, expected = sources[uid]
            if uid not in looked_up or not review:
                url = (
                    "review-source/" + uid
                    if review
                    else "source/" + uid + "?pack=" + result["pack"]
                )
                looked_up[uid] = info(lead, base + url)
            origin = looked_up[uid]
            for key, value in expected.items():
                assert origin[key] == hit[key] == value, (number, key)
            assert origin["id"] == uid and origin["quote"] == hit["quote"]
            assert clean(origin["quote"]) == clean(PAGES[(page - 1) % 100])
            found.append(page)
            checked += 1
            if len(found) == 20:
                break
        if target:
            gold = set(target)
            if not review and 1 in gold:
                gold.add(101)
            recalls.append(len(gold.intersection(found)) / len(gold))
            if gold.difference(found):
                misses[number] = sorted(gold.difference(found))
        else:
            negative[number] = len(found)
        print(route, number, found, result["paths"], result["elapsed_ms"], flush=True)
    print(
        route,
        "recall",
        mean(recalls),
        "misses",
        misses,
        "false_positives",
        negative,
        "verified",
        checked,
        "unique",
        len(looked_up),
        "paths",
        sorted(paths),
        flush=True,
    )
    assert checked and len(negative) == 5 and len(recalls) == 20
    assert paths == {"keyword", "semantic", "structured"}


def test_native(accounts, space, runtime, monkeypatch):
    name, _ = space
    assert name.startswith("caseaxis_test_") and len(PAGES) == 100
    migrate(name, "v13_retrieval")
    store = Store(name)
    try:
        files = [("冻结文字.pdf", document())]
        began = perf_counter()
        lead, _, root, body, _ = receive(accounts, runtime, monkeypatch, files)
        batch = start(lead, root, body)
        count = 0
        while parse_jobs.process_one(runtime):
            count += 1
            if count % 25 == 0:
                print("processed", count, flush=True)
            assert count < 310
        parsed = perf_counter()
        print("intake_parse", round(parsed - began, 3), flush=True)
        base = root.removesuffix("/parsing") + "/organization/retrieval/"
        ready = index(runtime, lead, base)
        print(
            "cold_index",
            round(ready - parsed, 3),
            "to_ready",
            round(ready - began, 3),
            flush=True,
        )
        run = info(lead, root + "/runs/" + batch["runs"][0]["id"])
        doc = body["items"][0]
        sources = {}
        for unit in run["units"]:
            page = unit["location"]["page"]
            assert clean(unit["text"]) == clean(PAGES[page - 1]), (page, unit["text"])
            sources[unit["id"]] = (
                page,
                {
                    "item_id": doc["item_id"],
                    "file_version_id": doc["file_version_id"],
                    "location": unit["location"],
                    "revision": 1,
                },
            )
        assert {page for page, _ in sources.values()} == set(range(1, 101))
        evaluate(lead, base, sources, True, began)
    finally:
        store.call("collections/drop")
