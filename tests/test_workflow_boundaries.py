"""EW-B/C/D。在解析器真实的位置结构上复现跨行漏检、单元格串行和未覆盖范围。"""

import pytest
from caseaxis.passages import passages

from tests.test_workflow import page, unit


def issue(location, code="TIMEOUT", severity="BLOCK", status="OPEN"):
    return {
        "location": location,
        "code": code,
        "severity": severity,
        "detail": "此处待核",
        "review": {"status": status},
    }


def lines(*texts):
    return [
        unit(i, text, {"type": "text", "line": i}) for i, text in enumerate(texts, 1)
    ]


@pytest.mark.parametrize(
    "text",
    [
        ("我不", "欠这笔钱。"),
        ("我不", "承认这件事。"),
        ("我没", "转。"),
        ("我未支", "付。"),
        ("从", "未发生。"),
        ("我无", "需再付。"),
        ("不", "必返还。"),
        ("我还没转。",),
        ("交付时间2026-", "09-03。"),
        ("交付时间2026/", "09/03。"),
        ("交付时间2026.", "09.03。"),
        ("交付时间2026年", "9月3日。"),
        ("还款时间为上", "个月。"),
        ("预定后", "天。"),
    ],
)
def test_split_fields(text):
    rows = lines(*text, "附页另记。")
    groups = passages(rows, [])
    assert "".join(g["text"] for g in groups) == "".join(u["text"] for u in rows)
    for g in groups[:-1]:
        assert g["risks"]
        for p in g["parts"]:
            assert not p["eligible"]
            assert g["text"][p["start"] : p["end"]] == rows[int(p["id"]) - 1]["text"]
    assert groups[-1]["text"] == "附页另记。"
    assert groups[-1]["parts"][0]["eligible"]


def test_evidence_description_is_not_hearsay():
    groups = passages(lines("证据说明分为", "原件及附页。", "据说还款了。"), [])
    assert not groups[0]["risks"]
    assert all(p["eligible"] for p in groups[0]["parts"])
    assert groups[1]["risks"] and not groups[1]["parts"][0]["eligible"]


def test_cross_page_hint_does_not_erase_risk():
    a, b = page(1, "我不"), page(2, "承认这件事。")
    a["location"]["y"] = 0.9
    b["location"].update(page=2, y=0.08)
    first, second = passages([a, b], [])
    assert second["boundary"] == "soft"
    assert all(g["risks"] and not g["parts"][0]["eligible"] for g in (first, second))


def test_scanned_table_cell_boundaries():
    def scanned(i, row, column=1, table=1):
        return page(
            i,
            "附记",
            method="OCR",
            confidence=0.98,
            cell={
                "model": "PP-Structure zh",
                "table": table,
                "row": row,
                "column": column,
            },
        )

    rows = [
        page(0, "上文", method="OCR", confidence=0.98),
        scanned(1, 1),
        scanned(2, 1),
        scanned(3, 2),
        scanned(4, 2, 2),
        scanned(5, 2, 2, 2),
        page(6, "下文", method="OCR", confidence=0.98),
    ]
    groups = passages(rows, [])
    assert [len(g["parts"]) for g in groups] == [1, 2, 1, 1, 1, 1]
    assert all(g["boundary"] == "hard" for g in groups)
    rows[2]["location"].update(page=2, y=0.08)
    rows[1]["location"]["y"] = 0.9
    assert passages(rows[1:3], [])[1]["boundary"] == "hard"


def test_pdf_timeout_and_unlocalized_block():
    rows = [page(1, "第一页附记。"), page(2, "第三页附记。")]
    rows[1]["location"]["page"] = 3
    assert all(
        g["parts"][0]["eligible"] for g in passages(rows, [issue({"part": "2"})])
    )
    assert [
        g["parts"][0]["eligible"] for g in passages(rows, [issue({"part": "3"})])
    ] == [True, False]
    for loc in ({}, {"part": "probe"}, {"page": 1, "w": 0, "x": 0.99}):
        assert passages(rows, [issue(loc)])[0]["parts"][0]["blocked"]


def test_pdf_single_box_and_page_level():
    rows = [page(1, "签收附记。"), page(2, "普通记录。", x=0.55)]
    target = dict(rows[0]["location"], x=0.1)
    groups = passages(rows, [issue(target, "OCR_UNCERTAIN", "SERIOUS")])
    assert groups[0]["parts"][0]["blocked"]
    assert groups[1]["parts"][0]["eligible"]
    for code, loc in [
        ("READ_ORDER", target),
        ("PAGE_SEQUENCE", target),
        ("MISSING", {"page": 1}),
    ]:
        assert all(
            not g["parts"][0]["eligible"] for g in passages(rows, [issue(loc, code)])
        )


def test_audio_gap_is_not_a_pause():
    def segment(i, start):
        return unit(
            i,
            "连续语句",
            {
                "type": "audio",
                "track": 0,
                "speaker": "说话人 1",
                "start_ms": start,
                "end_ms": start + 1000,
            },
            "TRANSCRIPT",
            method="ASR",
            precision="utterance",
            language="zh",
            overlap=False,
        )

    rows = [segment(1, 0), segment(2, 1300), segment(3, 2350)]
    gap = {"type": "audio", "track": 0, "start_ms": 1000, "end_ms": 1300}
    assert len(passages(rows, [])) == 1
    groups = passages(rows, [issue(gap)])
    assert [len(g["parts"]) for g in groups] == [1, 2]
    assert groups[1]["boundary"] == "hard"
    assert all(p["eligible"] for g in groups for p in g["parts"])
    for ignored in (
        issue(dict(gap, track=1)),
        issue(dict(gap, type="video")),
        issue(gap, status="REJECT"),
        issue(gap, severity="INFO"),
    ):
        assert len(passages(rows, [ignored])) == 1
    groups = passages(rows, [issue(dict(gap, start_ms=900))])
    assert groups[0]["parts"][0]["blocked"]
    assert groups[1]["parts"][0]["eligible"]
