"""EW-11 验证分段、目录和正式候选共用原文边界。"""

import pytest
from caseaxis import directory, parse_jobs
from caseaxis import fact_generation as facts
from caseaxis.passages import passages

from tests.test_continuity import source
from tests.test_intake_flow import data, headers, info
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_library import review, search
from tests.test_parsing import receive, start
from tests.test_parsing_impacts import accept_text
from tests.test_workflow_boundaries import issue


@pytest.mark.parametrize("kind", ["PDF", "OCR", "paragraph", "text", "audio", "video"])
def test_topic_and_summary(kind, monkeypatch):
    texts = ["听说。", "他已支付货款", "另一个问题是交货"]
    rows = [source(kind, i, t) for i, t in enumerate(texts)]
    for u in rows:
        u["review"]["revision"] = 1
        u["candidates"] = []
    groups = passages(rows, [])
    assert [g["text"] for g in groups] == [texts[0] + texts[1], texts[2]]
    plan, _ = directory.partition(
        "item", "合成材料", {"units": rows, "passages": groups}, set()
    )
    monkeypatch.setattr(directory.semantic_input, "related", lambda _: ({}, None))
    result, _ = directory.classify(plan)
    assert len(result) == 2
    assert result[0]["summary"] == texts[0] + texts[1]
    assert [r["location"] for g in result for r in g["refs"]] == [
        u["location"] for u in rows
    ]


@pytest.mark.parametrize("kind", ["audio", "video"])
def test_missing_speech(kind):
    rows = [source(kind, i, t) for i, t in enumerate(["尚未", "支付货款"])]
    gap = {"type": kind, "start_ms": 25000, "end_ms": 26500}
    assert passages(rows, [issue(gap, "UNCOVERED", "NORMAL")])[1]["boundary"] == "hard"
    del rows[1]["location"]["start_ms"]
    assert passages(rows, [])[1]["boundary"] == "hard"


def test_limits_and_incomplete(monkeypatch):
    monkeypatch.setattr(facts.semantic_input, "related", lambda *a, **kw: ({}, None))
    parts = [
        {
            "id": str(i),
            "unit_id": i,
            "run_id": "run",
            "item_id": "item",
            "file_version_id": "v",
            "quote": s,
        }
        for i, s in enumerate(["说明" * 460 + "尚未", "支付50万元。"], 1)
    ]

    def analyzed(selected, used=()):
        entry = {"id": "entry", "title": "材料", "parts": selected}
        return facts.analyze(
            facts.contexts(entry, used, lambda _: {1: (1, 2), 2: (1, 2)})
        )

    (only,) = analyzed(parts)
    assert only["refs"] == ["1", "2"] and "否定" in only["statement"]
    assert "仅摘录" in only["gap"]
    for result in (
        analyzed(parts[1:]),
        analyzed(parts[::-1]),
        analyzed(parts, {"1"}),
        analyzed([parts[0], dict(parts[1], item_id="other")]),
        analyzed([parts[0], dict(parts[1], file_version_id="v2")]),
    ):
        assert result and all(
            "待核" in g["statement"] and not g["amount"] for g in result
        )


def test_formal_context(accounts, runtime, monkeypatch):
    monkeypatch.setattr(facts.semantic_input, "related", lambda *a, **kw: ({}, None))
    content = "如果验收合格。\n才支付余款。\n甲方尚未\n支付50万元。"
    lead, _, root, body, _ = receive(
        accounts, runtime, monkeypatch, [("履行说明.txt", content.encode())]
    )
    url = root + "/runs/" + start(lead, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    run = info(lead, url)
    org = root.removesuffix("/parsing") + "/organization"
    units = [accept_text(lead, root, u) for u in run["units"]]
    for uid in units:
        review(lead, org, run["item_id"], uid)
    (entry,) = approve(lead, org, submit_draft(lead, org, [units]))["entries"]
    refs = info(lead, org + "/entries/" + entry)["record"]["parts"]
    before = info(lead, url)["units"]
    for count in (2, 0):
        result = data(
            lead.client.post(org + "/facts/generate", headers=headers(lead), json={})
        )
        assert result["generated"] == count
    records = search(lead, org, view="workspace")["records"]
    uses = {r["id"]: r["ref"] for r in records if r["kind"] == "use"}
    candidates = [r for r in records if r["kind"] == "fact"]
    for i, label in enumerate(["附条件陈述", "否定陈述"]):
        (fact,) = [f for f in candidates if label in f["statement"]]
        selected = refs[2 * i : 2 * i + 2]
        assert "".join(r["quote"] for r in selected) in fact["statement"]
        assert [uses[u] for u in fact["uses"]] == [r["id"] for r in selected]
        assert fact["state"] == "候选" and not fact["premise"]
    assert info(lead, url)["units"] == before


def test_indefinite_quantity_is_not_condition():
    texts = ["证据说明分为", "若干部分。", "已核校对说明。"]
    rows = [source("text", i, t) for i, t in enumerate(texts)]
    assert [g["text"] for g in passages(rows, [])] == [texts[0] + texts[1], texts[2]]
