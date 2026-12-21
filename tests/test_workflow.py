"""EW-B/C/D/E 单件范围、段落与隔离库写入。"""

from uuid import uuid4

import pytest
from caseaxis import parse_jobs
from caseaxis.passages import passages
from sqlalchemy import text

from tests.test_case_commands import data, headers, info
from tests.test_parsing import receive, start
from tests.test_parsing_impacts import accept_text


def unit(n, body, loc, kind="TEXT", **q):
    return {
        "id": str(n),
        "text": body,
        "location": loc,
        "kind": kind,
        "quality": {"method": "NATIVE", **q},
        "review": {"status": "OPEN"},
    }


def page(n, body, x=0.05, **q):
    return unit(
        n,
        body,
        {"type": "page", "page": 1, "x": x, "y": 0.1 + n * 0.04, "w": 0.4, "h": 0.03},
        "OCR" if q.get("method") == "OCR" else "TEXT",
        **q,
    )


@pytest.mark.parametrize("method", ["NATIVE", "OCR"])
def test_layout(method):
    rows = [
        page(n, s, method=method, confidence=0.98)
        for n, s in enumerate(
            ["甲方尚未支", "付人民币 50", "万元。", "第二条 交付", "另起一段。"]
        )
    ]
    rows.extend([page(5, "相邻栏", 0.55), page(6, "另一栏", 0.06)])
    g = passages(rows, [])
    assert g[0]["text"] == "甲方尚未支付人民币 50万元。"
    assert all(not p["eligible"] for p in g[0]["parts"])
    for row in g:
        for p in row["parts"]:
            assert row["text"][p["start"] : p["end"]] == rows[int(p["id"])]["text"]
    assert len(g) == 5
    assert not passages(
        [rows[-1]],
        [
            {
                "review": {"status": "OPEN"},
                "severity": "SERIOUS",
                "location": {"page": 1},
                "detail": "缺失",
            }
        ],
    )[0]["parts"][0]["eligible"]


def test_boundaries():
    for typ, kind in (
        ("paragraph", "TEXT"),
        ("cell", "CELL"),
        ("message", "MESSAGE"),
        ("cell", "TRANSACTION"),
    ):
        assert (
            len(
                passages(
                    [
                        unit(i, "同一张纸", {"type": typ, "paragraph": i}, kind)
                        for i in (1, 2)
                    ],
                    [],
                )
            )
            == 2
        )

    def voice(i, who, start):
        return unit(
            i,
            "发言",
            {"type": "audio", "start_ms": start, "end_ms": start + 250, "speaker": who},
            "TRANSCRIPT",
            method="ASR",
            precision="utterance",
            language="zh",
        )

    rows = [
        voice(i, w, t)
        for i, (w, t) in enumerate(
            [
                ("甲", 0),
                ("甲", 270),
                ("甲", 550),
                ("乙", 850),
                ("乙", 960),
                ("乙", 4000),
                ("", 4500),
            ]
        )
    ]
    assert [len(g["parts"]) for g in passages(rows, [])] == [3, 1, 1, 1, 1]
    assert not passages([rows[-1]], [])[0]["parts"][0]["eligible"]


def test_transaction(accounts, runtime, monkeypatch, space):
    b, a, root, body, _ = receive(
        accounts,
        runtime,
        monkeypatch,
        [
            (
                "测试.txt",
                "材料附记。\n另附收件记录。\n签收页另附。\n尚未支\n付50万元。".encode(),
            )
        ],
    )
    run = start(b, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    url = root + "/runs/" + run
    r = info(b, url)
    assert len(r["passages"]) == 4
    ordinary, _other, _third, *_risky = r["units"]
    first = accept_text(b, root, ordinary)
    r = info(b, url)
    endpoint = (
        root.removesuffix("/parsing")
        + "/organization/items/"
        + r["item_id"]
        + "/batch-reviews"
    )

    def pack(res, idx):
        return {
            "run_id": run,
            "file_version_id": res["file_version_id"],
            "source_revision": res["source_revision"],
            "selected": [
                {
                    "id": res["units"][i]["id"],
                    "revision": res["units"][i]["review"]["revision"],
                }
                for i in idx
            ],
            "reason": "核对附记",
        }

    def send(res, idx, **kw):
        return b.client.post(
            endpoint,
            headers=headers(b, res["item_revision"]),
            json={**pack(res, idx), **kw},
        )

    assert send(r, [1, 3]).status_code == 409
    assert send(r, [1, 1]).status_code == 422
    assert send(r, [1], source_revision=-1).status_code == 412
    assert (
        send(r, [1], selected=[{"id": str(uuid4()), "revision": 1}]).status_code == 412
    )
    assert a.client.post(
        endpoint, headers=headers(a, r["item_revision"]), json=pack(r, [1])
    ).status_code in (403, 404)
    assert info(b, url)["units"][1]["review"]["status"] == "OPEN"
    args = {"headers": headers(b, r["item_revision"]), "json": pack(r, [0, 1])}
    rec = data(b.client.post(endpoint, **args))
    assert rec["versions"][ordinary["id"]] == first
    assert rec == data(b.client.post(endpoint, **args))
    assert (
        b.client.post(endpoint, headers=args["headers"], json=pack(r, [2])).status_code
        == 409
    )
    assert send(r, [2]).status_code == 412
    r = info(b, url)
    final = data(send(r, [2]))
    with space[1].connect() as c:
        for table, expect in [
            ("parse_history", 3),
            ("material_version", 2),
            ("evidence_version", 0),
        ]:
            assert c.scalar(text(f"SELECT count(*) FROM {table}")) == expect
        assert (
            c.scalar(
                text("SELECT count(*) FROM material_part WHERE material_version_id=:v"),
                {"v": final["id"]},
            )
            == 3
        )
    assert info(b, url)["units"][4]["review"]["status"] == "OPEN"
