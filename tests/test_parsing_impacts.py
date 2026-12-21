"""从解析片段到事实的金额校正。检查版本、两处引用和当前授权范围。"""

from __future__ import annotations

import pytest
from caseaxis import parse_formats, parse_jobs
from sqlalchemy import text

from tests.test_intake_flow import data, headers, info, post
from tests.test_org_access import grant
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_facts import propose
from tests.test_org_library import review, search
from tests.test_parsing import receive, start


def accept_text(lead, root, unit):
    record = unit["review"]
    accepted = post(
        lead,
        root + "/reviews/" + record["id"] + "/decisions",
        {"text": unit["text"], "decision": "ACCEPT", "reason": "逐行核对合成原件"},
        record["revision"],
    )
    return accepted["unit_id"]


def test_replayed_amount_correction(accounts, runtime, monkeypatch, request):
    if not request.config.getoption("--live") or not all(
        path.is_file() for path in parse_formats.executor("txt")
    ):
        pytest.skip("通过 --live 在独立解析环境验证跨引用校正")
    before = "借款本金为500000元"
    after = "借款本金为450000元"
    other = "不受影响的签收条款"
    raw = (before + "\r\n" + other).encode()
    lead, assistant, parsing, body, paths = receive(
        accounts, runtime, monkeypatch, files=[("合成核对.txt", raw)]
    )
    batch = start(lead, parsing, body)
    assert parse_jobs.process_one(runtime)
    url = parsing + "/runs/" + batch["runs"][0]["id"]
    run = info(lead, url)
    assert run["status"] == "SUCCEEDED" and len(run["units"]) == 2
    case = parsing.removesuffix("/parsing")
    org = case + "/organization"
    key = run["item_id"]
    item = org + "/items/" + key
    detail = info(lead, item)
    assert search(lead, org, query=before)["total"] == 0
    unit, untouched = [accept_text(lead, parsing, u) for u in run["units"]]
    assert search(lead, org, query=before)["total"] == 0
    for uid in (unit, untouched):
        review(lead, org, key, uid)
    entries = approve(lead, org, submit_draft(lead, org, [[unit], [untouched]]))[
        "entries"
    ]
    original_ref, independent_ref = [
        info(lead, org + "/entries/" + e)["record"]["parts"][0]["id"] for e in entries
    ]
    original_url = org + "/refs/" + original_ref
    independent_url = org + "/refs/" + independent_ref
    assert search(lead, org, view="entries", query=before)["total"] == 1
    assert search(lead, org, view="entries", query=other)["total"] == 1
    member = info(lead, paths[0].split("/items")[0])["uploader_id"]
    assert assistant.client.get(original_url).status_code == 403
    read = grant(
        lead,
        case,
        member,
        "read_original",
        {"kind": "item", "ids": [key], "levels": ["L2"]},
    )
    assert search(assistant, org, query=before)["total"] == 1
    prop = propose(lead, org, original_ref, "借款本金是否已经交付")
    # 第一处引用整句，第二处只引用其中的金额。两处都指向同一版本。
    start_amount = before.index("500000")
    second = post(
        lead,
        org + "/propositions/" + prop["id"] + "/uses",
        {
            "ref": original_ref,
            "purpose": "核对本金数字",
            "direction": "正向",
            "lawyer": True,
            "start": start_amount,
            "end": start_amount + 6,
        },
        prop["revision"],
    )
    assert second["id"] != prop["use"]
    payload = {
        "statement": "合成借条记载本金",
        "uses": [prop["use"], second["id"]],
        "amount": "500000",
    }
    draft = post(
        lead, org + "/propositions/" + prop["id"] + "/facts", payload, 1, expected=201
    )
    fact = post(
        lead,
        org + "/facts/" + draft["id"] + "/decisions",
        payload | {"decision": "律师确认", "reason": "核对原文", "scope": "陈述事实"},
        draft["revision"],
    )
    fact_url = org + "/facts/" + fact["id"]
    assert info(lead, fact_url)["record"]["premise"]
    first = info(lead, original_url)
    independent = info(lead, independent_url)
    assert first["part"]["unit_id"] == unit and not first["history"]
    revision = info(lead, item)["revision"]
    request_body = {
        "unit_id": unit,
        "file_version_id": detail["file_version_id"],
        "decision": "采纳",
        "field": "原文",
        "value": after,
        "reason": "更正原文识别金额",
    }
    h = headers(lead, revision)
    correction = data(lead.client.post(item + "/reviews", json=request_body, headers=h))
    assert (
        data(lead.client.post(item + "/reviews", json=request_body, headers=h))
        == correction
    )
    # Another view of the same amount still holds the stale revision.
    assert (
        lead.client.post(
            item + "/reviews", json=request_body, headers=headers(lead, revision)
        ).status_code
        == 412
    )
    changed = correction["unit"]
    assert changed != unit
    history = info(lead, org + "/units/" + changed)
    assert history["record"]["quote"] == after
    assert {u["quote"] for u in history["history"]} == {before, after}
    assert history["record"]["location"] == run["units"][0]["location"]
    past = info(lead, original_url)
    assert past["history"] and past["part"] == first["part"]
    assert past["original"]["sha256"] == detail["sha256"]
    assert info(lead, url)["units"][0]["text"] == before
    assert info(lead, independent_url)["part"] == independent["part"]
    assert not info(lead, independent_url)["history"]
    assert not info(lead, org + "/units/" + untouched)["record"]["impact"]
    affected = info(lead, fact_url)["record"]
    assert not affected["premise"] and affected["validity"] == "需复核"
    with runtime.db.connect() as db:
        targets = (
            db.execute(
                text(
                    "SELECT target_id::text FROM org_impact WHERE cause_id=:v AND reason='原文已校正'"
                ),
                {"v": changed},
            )
            .scalars()
            .all()
        )
    assert targets.count(fact["id"]) == 1
    assert {unit, prop["use"], second["id"], entries[0]} <= set(targets)
    assert untouched not in targets and entries[1] not in targets
    assert search(assistant, org, view="entries", query=other)["total"] == 1
    assert search(lead, org, query=after)["total"] == 0
    assert search(assistant, org, query=after)["total"] == 0
    review(lead, org, key, changed)
    assert search(lead, org, query=after)["total"] == 1
    assert search(assistant, org, query=after)["total"] == 1
    assert search(assistant, org, query=before)["total"] == 0
    assert search(assistant, org, view="entries", query=before)["total"] == 0
    assert info(assistant, original_url)["part"]["quote"] == before
    assert info(assistant, original_url)["history"]
    post(
        lead,
        case + "/grants/" + read["id"] + "/revoke",
        {"reason": "授权收回"},
        1,
        "revoke",
        read["id"],
    )
    assert assistant.client.get(original_url).status_code == 403
    assert (
        assistant.client.post(
            org + "/search", headers=assistant.headers, json={"query": after}
        ).status_code
        == 403
    )


def test_partial_transcript_supplement_reparse(accounts, runtime, monkeypatch, request):
    """AT-90 业务联测。合成 WAV，注入分片转写及第二段故障，不测语音识别率。"""
    import io
    import wave

    tools = [parse_formats.TOOLS / name for name in ("ffmpeg.exe", "ffprobe.exe")]
    if not request.config.getoption("--live") or not all(
        path.is_file() for path in [*tools, *parse_formats.executor("wav")]
    ):
        pytest.skip("通过 --live 在本地媒体环境验证补录与重解析")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(64000))
    raw = buf.getvalue()
    lead, _, parsing, body, _ = receive(
        accounts, runtime, monkeypatch, [("合成故障.wav", raw)]
    )
    org = parsing.removesuffix("/parsing") + "/organization"
    batch = start(lead, parsing, body)
    old_id = batch["runs"][0]["id"]
    url = parsing + "/runs/" + old_id
    health = parsing + "/health?batch_id=" + batch["id"]
    first, second = "a_0_1000_0_0", "a_1000_2000_0_0"
    start_loc = {"type": "audio", "track": 0, "start_ms": 0, "end_ms": 1000}
    gap = dict(start_loc, start_ms=1000, end_ms=2000)
    opening = "双方核对收款情况"
    manual = "经回听确认尚未收到尾款"
    automatic = "已经收到尾款"

    def complete(part, output):
        lease = parse_jobs.claim(runtime)
        assert lease
        with runtime.db.begin() as db:
            assert parse_jobs.begin(db, lease)[1] == part
        with runtime.db.begin() as db:
            assert parse_jobs.finish(db, lease, output)

    def transcript(loc, value):
        return {"units": [{"kind": "TRANSCRIPT", "location": loc, "text": value}]}

    def run_segments(last):
        complete(
            "probe", {"parts": [first, second], "part_seconds": {first: 1, second: 1}}
        )
        complete(first, transcript(start_loc, opening))
        complete(second, last)

    def check_original_metrics():
        original = info(lead, url)
        assert original["status"] == "PARTIAL_SUCCESS"
        assert original["failed_parts"] == [second]
        assert [u["text"] for u in original["units"]] == [opening]
        assert original["issues"][0]["location"] == gap
        stats = info(lead, health)
        assert stats["partial"] == 1 and stats["complete"] == 0
        assert {e["code"]: e["count"] for e in stats["issues"]} == {
            "ASR_UNAVAILABLE": 1,
            "UNCOVERED": 1,
        }
        with runtime.db.connect() as db:
            count = db.scalar(
                text(
                    "SELECT sum((usage->>'texts')::int) FROM invocation_log WHERE run_id=:r"
                ),
                {"r": old_id},
            )
            assert count == 1
            failed = db.execute(
                text("""SELECT v.execution_status, v.uncovered FROM work_result v
                        JOIN work_unit w ON w.accepted_result_id=v.id
                        WHERE w.run_id=:r AND w.part=:part"""),
                {"r": old_id, "part": second},
            ).one()
            assert failed.execution_status == "FAILED"
            assert failed.uncovered == [{"part": second, "code": "ASR_UNAVAILABLE"}]
        return original

    run_segments(
        {
            "issues": [
                {
                    "code": "ASR_UNAVAILABLE",
                    "location": gap,
                    "severity": "BLOCK",
                    "detail": "合成故障，第二段未能转写",
                }
            ]
        }
    )
    run = check_original_metrics()
    key = run["item_id"]
    issue = run["issues"][0]["review"]
    reason = "合成故障回听后人工补录"
    decisions = parsing + "/reviews/" + issue["id"] + "/decisions"
    rejected = lead.client.post(
        decisions,
        json={"decision": "ACCEPT", "reason": reason},
        headers=headers(lead, issue["revision"]),
    )
    assert rejected.status_code == 422
    unchanged = info(lead, url)["issues"][0]["review"]
    assert unchanged == issue and unchanged["status"] == "OPEN"
    assert not unchanged["history"] and info(lead, health)["pending"] == 2
    uid = post(
        lead,
        decisions,
        {"decision": "ACCEPT", "text": manual, "reason": reason},
        issue["revision"],
    )["unit_id"]
    assert search(lead, org, query=manual)["total"] == 0
    review(lead, org, key, uid)
    assert search(lead, org, query=manual)["total"] == 1
    entry = approve(lead, org, submit_draft(lead, org, [[uid]]))["entries"][0]
    ref = info(lead, org + "/entries/" + entry)["record"]["parts"][0]["id"]
    origin = info(lead, org + "/refs/" + ref)
    assert origin["part"]["quote"] == manual and origin["part"]["unit_id"] == uid
    before = check_original_metrics()
    reviewed = before["issues"][0]["review"]
    assert reviewed["status"] == "ACCEPT"
    (event,) = reviewed["history"]
    assert event["unit_id"] == uid and event["action"] == "ACCEPT"
    assert event["text"] == manual and event["reason"] == reason
    assert event["created_at"] and event["author"]

    again = post(lead, url + "/reparse", {}, before["revision"])
    run_segments(transcript(gap, automatic))
    new = info(lead, parsing + "/runs/" + again["id"])
    assert new["previous_id"] == old_id and new["id"] != old_id
    assert new["file_version_id"] == before["file_version_id"]
    assert new["status"] == "SUCCEEDED" and not new["failed_parts"]
    assert [u["text"] for u in new["units"]] == [opening, automatic]
    current = new["units"][1]
    assert current["id"] != uid and current["location"] == gap
    assert current["review"]["status"] != "ACCEPT" and not current["review"]["history"]
    old = check_original_metrics()
    assert old["issues"] == before["issues"] and old["units"] == before["units"]
    prior = info(lead, org + "/units/" + uid)["record"]
    assert prior["source"] == "SUPPLEMENT" and prior["run_id"] == old_id
    assert prior["location"] == current["location"] and prior["quote"] == manual
    assert info(lead, org + "/refs/" + ref)["part"] == origin["part"]
    assert search(lead, org, query=manual)["total"] == 1
    assert search(lead, org, query=automatic)["total"] == 0
    media = lead.client.get(parsing + "/items/" + key + "/media")
    assert media.content == raw
