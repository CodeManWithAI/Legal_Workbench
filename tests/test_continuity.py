"""EW-11 预期边界按原单元序号给出，验证分界和引用可逆性。"""

import pytest
from caseaxis.directory import partition
from caseaxis.passages import passages

from tests.test_workflow import page, unit


def source(kind, n, text):
    if kind in ("PDF", "OCR"):
        return page(
            n, text, method="OCR" if kind == "OCR" else "NATIVE", confidence=0.99
        )
    if kind in ("audio", "video"):
        start = [0, 26500, 28900][n]
        return unit(
            n,
            text,
            {
                "type": kind,
                "speaker": "A",
                "start_ms": start,
                "end_ms": [25000, 28800, 30100][n],
            },
            "TRANSCRIPT",
            method="ASR",
            language="zh",
            precision="utterance",
        )
    return unit(
        n, text, {"type": kind, "paragraph" if kind == "paragraph" else "line": n}
    )


@pytest.mark.parametrize("kind", ["PDF", "OCR", "text", "paragraph", "audio", "video"])
@pytest.mark.parametrize(
    "first,second",
    [
        ("如果验收合格。", "才支付余款"),
        ("我尚未。", "支付货款"),
        ("付款金额为50。", "万元"),
    ],
)
def test_meaning(kind, first, second):
    rows = [
        source(kind, i, t) for i, t in enumerate([first, second, "另一笔借款明年到期"])
    ]
    for u in rows:
        u["candidates"] = []
        u["review"]["revision"] = 1
    groups = passages(rows, [])
    assert [g["text"] for g in groups] == [first + second, rows[-1]["text"]]
    assert [[p["id"] for p in g["parts"]] for g in groups] == [["0", "1"], ["2"]]
    plan, skipped = partition(
        "item", "材料", {"units": rows, "passages": groups}, set()
    )
    assert not skipped and len(plan) == 2 and "另一事项" in plan[1]["basis"][0]
    assert [(r["text"], r["location"]) for g in plan for r in g["refs"]] == [
        (u["text"], u["location"]) for u in rows
    ]


@pytest.mark.parametrize("kind", ["CELL", "TRANSACTION", "MESSAGE"])
def test_separate_records(kind):
    rows = [
        unit(i, t, {"type": "message" if kind == "MESSAGE" else "cell", "row": i}, kind)
        for i, t in enumerate(["尚未", "支付货款"])
    ]
    assert [g["boundary"] for g in passages(rows, [])] == ["hard", "hard"]


@pytest.mark.parametrize(
    "change", [{"speaker": "B"}, {"speaker": ""}, {"start_ms": 40000}]
)
def test_separate_speech(change):
    rows = [source("audio", i, t) for i, t in enumerate(["尚未", "支付货款"])]
    rows[1]["location"].update(change)
    assert [g["boundary"] for g in passages(rows, [])] == ["hard", "hard"]
