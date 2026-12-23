"""两套独立合成案件覆盖主办确认、派发、幂等、旧版失效和交接。"""

from uuid import uuid4

import pytest
from caseaxis import mining_engine, mining_worker
from sqlalchemy import text

from database.migrate import migrate
from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import post
from tests.test_org_access import grant
from tests.test_org_library import make_unit, prepare_kit, review

QUESTION = "核对借款32万元实际交付的差额"
QUOTES = [
    "借款人：陈某，借条载明32万元。",
    "陈某转账回单27.8万元。",
    "聊天中提到李某代收余款。",
]


def load(kit):
    lead, _, _, root, _, items = kit
    sources = {}
    for item, quote in zip(items, QUOTES, strict=True):
        uid = make_unit(lead, root, item, quote=quote)
        review(lead, root, item, uid)
        sources[uid] = quote
    make_unit(lead, root, items[0], quote="不得采用的未纳入内容。")
    return sources


@pytest.fixture(scope="module")
def ready(kit, space):
    migrate(space[0], "v16_mining")
    return load(kit)


def request(user, path, body, revision=None, *, key=None):
    return user.client.post(path, headers=headers(user, revision, key), json=body)


def start(lead, base):
    view = info(lead, base)
    payload = {
        "version": view["plan"]["version"],
        "mode": "rules",
        "question": QUESTION,
    }
    key = uuid4()
    first = data(request(lead, base + "/start", payload, key=key))
    assert first == data(request(lead, base + "/start", payload, key=key))
    assert (
        request(
            lead, base + "/start", payload | {"question": "换题"}, key=key
        ).status_code
        == 409
    )
    assert request(lead, base + "/start", payload).status_code == 409
    return base + "/" + first["id"]


def advance(runtime, lead, path, expected):
    for _ in range(9):
        mining_worker.tick(runtime)
        row = info(lead, path)["run"]
        if row["state"] != "RUNNING":
            assert row["state"] == expected
            return row
    pytest.fail("分支没有在预期轮数内完成")


def count_state(admin):
    with admin.begin() as conn:
        return {
            t: conn.scalar(text(f"SELECT count(*) FROM {t}"))
            for t in (
                "fact_version",
                "evidence_version",
                "budget_account",
                "budget_hold",
                "usage_entry",
                "legal_request",
                "legal_point_event",
            )
        }


def test_lifecycle(kit, ready, space, runtime):
    lead, assistant, case, root, paths, items = kit
    base = root + "/mining"
    member = info(lead, paths[0].split("/items")[0])["uploader_id"]
    grant(
        lead,
        case,
        member,
        "read_original",
        {"kind": "item", "ids": items[:1], "levels": ["L2"]},
    )
    assert assistant.client.get(base).status_code in (403, 404)
    view = info(lead, base)
    plan = view["plan"]
    assert plan["eligible"] == 3 and not plan["omitted"] and plan["limit"] == 8
    assert {s["id"]: s["quote"] for s in plan["sources"]} == ready
    assert "不得采用" not in str(view)
    payload = {"version": plan["version"], "question": QUESTION, "mode": "rules"}
    assert request(assistant, base + "/start", payload).status_code in (403, 404)
    for change in ({"question": ""}, {"mode": "cloud"}, {"sources": []}):
        assert request(lead, base + "/start", payload | change).status_code == 400
    assert (
        request(lead, base + "/start", payload | {"version": "old"}).status_code == 412
    )
    assert info(lead, base)["history"] == view["history"]
    before = count_state(space[1])
    path = start(lead, base)
    other = new(lead) + "/organization/mining/" + path.split("/")[-1]
    assert lead.client.get(other).status_code == 404
    assert assistant.client.get(path).status_code in (403, 404)
    running = info(lead, path)["run"]
    assert running["used"] == 0 and len(running["branches"]) == 6
    waiting = advance(runtime, lead, path, "WAITING")
    initial = {b["skill"]: b for b in waiting["branches"]}
    assert set(initial) == set(mining_engine.SKILLS) and waiting["used"] == 6
    for branch in initial.values():
        assert set(branch["covered"]) == set(ready) and not branch["uncovered"]
        for finding in branch["findings"]:
            assert finding["hypothesis"] is True and finding["review"] is None
            assert finding["refs"] and all(
                ref["quote"] in ready[ref["id"]] for ref in finding["refs"]
            )
    difference = initial["C05"]["findings"][0]
    assert "42,000.00" in difference["text"] and len(difference["refs"]) == 2
    assert {s["skill"] for s in waiting["suggestions"]} == {"C06", "C10"}
    revision = waiting["revision"]
    decision = path + "/decision"
    key = uuid4()
    approval = {"choice": "approve"}
    assert request(lead, decision, approval, revision - 1).status_code == 412
    receipt = data(request(lead, decision, approval, revision, key=key))
    assert receipt == data(request(lead, decision, approval, revision, key=key))
    assert request(lead, decision, approval, receipt["revision"]).status_code == 409
    complete = advance(runtime, lead, path, "REVIEW")
    assert complete["batch_id"] and complete["decision"] == "approve"
    assert complete["used"] == 8 and len(complete["branches"]) == 8
    assert {b["skill"] for b in complete["branches"] if b["phase"] == "SPECIAL"} == {
        "C06",
        "C10",
    }
    assert request(lead, decision, approval, complete["revision"]).status_code == 409
    version = complete["revision"]
    url = path + "/review"
    body = {
        "branch_id": initial["C05"]["id"],
        "index": 0,
        "decision": "采纳",
        "reason": "仅作待核记录",
    }
    assert request(lead, url, body | {"index": -1}, version).status_code == 400
    assert (
        request(lead, url, body | {"branch_id": str(uuid4())}, version).status_code
        == 404
    )
    for opinion in ("采纳", "驳回", "退回"):
        body["decision"] = opinion
        key = uuid4()
        saved = data(request(lead, url, body, version, key=key))
        assert saved == data(request(lead, url, body, version, key=key))
        version = saved["revision"]
        state = info(lead, path)["run"]
        assert state["state"] == "REVIEW" and state["used"] == 8
        branch = next(b for b in state["branches"] if b["id"] == body["branch_id"])
        assert branch["findings"][0]["review"]["decision"] == opinion
    with space[1].begin() as conn:
        assert (
            conn.scalar(
                text("SELECT count(*) FROM mining_review WHERE branch_id=:b"),
                {"b": body["branch_id"]},
            )
            == 3
        )
        audit = conn.execute(
            text("""SELECT details,result_ref FROM case_audit
          WHERE action LIKE 'org_mining%' AND outcome='ok'""")
        ).all()
        assert audit and all(
            token not in str(audit) for token in [QUESTION, "仅作待核记录", *QUOTES]
        )
    assert count_state(space[1]) == before


def test_skip_cancel_and_recovery(kit, ready, runtime, space):
    lead, _, _, root, *_ = kit
    base = root + "/mining"
    path = start(lead, base)
    # 模拟执行进程在派发后退出，原租约已过期。其余分支首次执行。
    with space[1].begin() as conn:
        conn.execute(
            text("""UPDATE mining_branch SET status='RUNNING',attempts=1,
            started_at=now(),lease=gen_random_uuid(),lease_until=now()-interval '1 minute'
            WHERE run_id=:r AND skill='C05'"""),
            {"r": path.split("/")[-1]},
        )
    waiting = advance(runtime, lead, path, "WAITING")
    assert next(b for b in waiting["branches"] if b["skill"] == "C05")["attempts"] == 2
    data(request(lead, path + "/decision", {"choice": "skip"}, waiting["revision"]))
    complete = info(lead, path)["run"]
    assert complete["state"] == "REVIEW" and complete["decision"] == "skip"
    assert not complete["batch_id"] and len(complete["branches"]) == 6
    path = start(lead, base)
    rev = info(lead, path)["run"]["revision"]
    key = uuid4()
    cancelled = data(request(lead, path + "/cancel", {}, rev, key=key))
    assert cancelled == data(request(lead, path + "/cancel", {}, rev, key=key))
    mining_worker.tick(runtime)
    stopped = info(lead, path)["run"]
    assert stopped["state"] == "CANCELLED" and not stopped["used"]
    assert all(
        b["status"] == "CANCELLED" and not b["findings"] for b in stopped["branches"]
    )


def test_invalid_finding_timeout_and_deadline(kit, ready, runtime, space, monkeypatch):
    lead, _, _, root, *_ = kit
    base = root + "/mining"
    path = start(lead, base)
    original = mining_engine.analyze

    def broken(skill, *args, **kwargs):
        if skill == "C06":
            raise TimeoutError
        result = original(skill, *args, **kwargs)
        if skill == "C05":
            result["findings"][0]["refs"][0]["quote"] = "错误引文"
        return result

    with monkeypatch.context() as patch:
        patch.setattr(mining_engine, "analyze", broken)
        partial = advance(runtime, lead, path, "WAITING")
    by_skill = {b["skill"]: b for b in partial["branches"]}
    for skill in ("C05", "C06"):
        branch = by_skill[skill]
        assert branch["status"] == "UNCOVERED" and not branch["findings"]
        assert set(branch["uncovered"]) == set(ready) and not branch["covered"]
    assert by_skill["C03"]["status"] == "FOUND"
    assert all(s["skill"] != "C10" for s in partial["suggestions"])
    data(request(lead, path + "/decision", {"choice": "skip"}, partial["revision"]))
    path = start(lead, base)
    with space[1].begin() as conn:
        conn.execute(
            text(
                "UPDATE mining_run SET deadline=now()-interval '1 minute' WHERE id=:r"
            ),
            {"r": path.split("/")[-1]},
        )
    expired = advance(runtime, lead, path, "REVIEW")
    assert expired["used"] == 0 and not expired["suggestions"]
    assert all(b["status"] == "UNCOVERED" and b["reason"] for b in expired["branches"])


def test_version_and_handover(accounts, runtime, space, request):
    migrate(space[0], "v16_mining")
    separate = prepare_kit(accounts, space, runtime, request)
    lead, _, case, root, _, items = separate
    sources = load(separate)
    base = root + "/mining"
    path = start(lead, base)
    waiting = advance(runtime, lead, path, "WAITING")
    uid = next(iter(sources))
    corrected = review(
        lead, root, items[0], uid, "采纳", field="原文", value="借条金额改为33万元。"
    )
    latest = info(lead, path)["run"]
    assert (
        latest["state"] == "STALE" and not latest["branches"] and not latest["question"]
    )
    stale = lead.client.post(
        path + "/decision",
        headers=headers(lead, waiting["revision"]),
        json={"choice": "approve"},
    )
    assert stale.status_code == 412
    review(lead, root, items[0], corrected["unit"])
    active = start(lead, base)
    successor = accounts["successor"]
    post(
        lead,
        case + "/handover",
        {
            "new_lead_id": data(successor.session())["membership_id"],
            "reason": "演练交接",
        },
        info(lead, case)["revision"],
        "handover",
    )
    mining_worker.tick(runtime)
    assert lead.client.get(active).status_code in (403, 404)
    assert successor.client.get(active).status_code == 404
    assert info(successor, base)["history"] == []
    with space[1].begin() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM mining_branch WHERE run_id=:r AND started_at IS NOT NULL"
                ),
                {"r": active.split("/")[-1]},
            )
            == 0
        )
