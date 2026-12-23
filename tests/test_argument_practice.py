"""演练隔离、逐问修订、停用和复盘。无外部模型调用。"""

import pytest
from caseaxis import argument_roles as roles
from caseaxis import argument_scope, argument_worker
from sqlalchemy import text

from tests.test_argument_amounts import ROUTE, result
from tests.test_argument_pipeline import challenge
from tests.test_argument_roles import ref
from tests.test_argument_standard import checks, execute
from tests.test_arguments import db19, enable, ready  # noqa: F401
from tests.test_case_commands import info, new
from tests.test_case_team import post
from tests.test_reasoning import fail


def grant(db, source, monkeypatch):
    with db.connect() as conn:
        pair = conn.execute(
            text("SELECT case_id,owner_id FROM argument_run WHERE id=:id"),
            {"id": source},
        ).one()
    monkeypatch.setenv("CASEAXIS_HEARING", "1")
    monkeypatch.setenv("CASEAXIS_HEARING_GRANTS", f"{pair.case_id}/{pair.owner_id}")
    monkeypatch.setattr(roles, "practice_route", lambda: ROUTE)
    monkeypatch.setattr(roles, "generate", practice_reply)


def practice_reply(packet, route, timeout):
    phase, ctx = packet["phase"], packet["context"]
    assert ctx["practice"] and route == ROUTE
    from caseaxis import argument_protocol

    prompt, _ = argument_protocol.request(packet)
    assert "隔离的模拟开庭" in prompt
    envelope = result(packet, route, "仅供演练")
    refs = [ref(s) for s in ctx["sources"] if s["kind"] != "element"]
    if phase == "preread":
        assert not ctx["parts"]
        rows = [
            {
                "kind": "precheck",
                "key": "I01",
                "refs": refs,
                "text": "预读材料",
                "gap": "核对原件",
            }
        ]
    elif phase in ("challenge", "followup"):
        assert all(p["kind"] != "precheck" for p in ctx["parts"])
        follow = phase == "followup"
        rows = [
            challenge(
                "A02" if follow else "A01",
                refs=refs,
                text="如何核对原件？" if follow else "请说明证明目的。",
            )
        ]
    else:
        assert phase == "review"
        rows = checks(ctx, clean=False)
    envelope["output"]["records"] = rows
    return envelope


@pytest.fixture
def sample(accounts, db19, monkeypatch, runtime):  # noqa: F811
    monkeypatch.setenv("CASEAXIS_ARGUMENT_STANDARD", "1")
    monkeypatch.setattr(argument_scope, "local_route", lambda: ROUTE)
    lead = accounts["lead"]
    case = new(lead)
    path = case + "/organization/arguments"
    source, _ = execute(lead, runtime, monkeypatch, path, ready(lead, case), "normal")
    url = path + "/runs/" + source["id"]
    body = {
        "action": "start",
        "confirmed": True,
        "binding": ROUTE["binding"],
        "limit": 2,
        "statement": "律师演练陈述",
        "purpose": "核对规则",
        "element": "M01",
        "refs": ["L01"],
    }
    fail(lead, url + "/practice", body, 404, source["revision"])
    grant(db19, source["id"], monkeypatch)

    def send(action, **kwargs):
        if action == "start":
            payload = body | kwargs
        else:
            run = latest()
            payload = dict(
                session=run["id"], revision=run["revision"], action=action, **kwargs
            )
        return post(lead, url + "/practice", payload, source["revision"], expected=201)

    def latest():
        return info(lead, url)["practice"]["items"][0]

    return send, latest, lead, url, source


def test_independent_session(sample, runtime, monkeypatch):
    send, latest, lead, url, source = sample
    send("start")
    assert argument_worker.tick(runtime) and argument_worker.tick(runtime)
    assert latest()["round"] == 1 and latest()["state"] == "WAITING_USER"
    send("pause")
    paused = latest()
    monkeypatch.setenv("CASEAXIS_HEARING_GRANTS", "")
    fail(
        lead,
        url + "/practice",
        {"session": paused["id"], "action": "resume", "revision": paused["revision"]},
        404,
        source["revision"],
    )
    assert "practice" not in info(lead, url)


def test_hearing_to_review_and_replay(sample, runtime):
    send, latest, lead, url, source = sample
    first = send("start")
    assert argument_worker.tick(runtime) and argument_worker.tick(runtime)
    assert latest()["round"] == 1 and latest()["state"] == "WAITING_USER"
    send("pause")
    send("resume")
    send("clarify", text="请明确核对范围。")
    send("followup", confirmed=True)
    assert argument_worker.tick(runtime)
    assert latest()["round"] == 2
    send("answer", text="核对当前材料。", refs=["L01"])
    send("revise", text="仅核对当前版本。", refs=["L01"])
    send("review", confirmed=True)
    assert argument_worker.tick(runtime)
    assert latest()["state"] == "REVIEWED" and latest()["calls"] == 4
    send("object", text="本次复盘保留异议。")
    saved = latest()["turns"]
    assert len([t for t in saved if t["kind"] == "check"]) == 7
    assert {"answer", "revise", "object"} <= {t["kind"] for t in saved}
    second = send("start", limit=1)
    assert second["id"] != first["id"]
    send("end")
    assert latest()["state"] == "ENDED"
    report = info(lead, url)
    assert report["practice"]["items"][1]["turns"] == saved
    assert (
        report["revision"] == source["revision"] and report["parts"] == source["parts"]
    )
    assert not argument_worker.tick(runtime)


def test_max_round_and_missing_answer(sample, runtime):
    send, latest, lead, url, source = sample
    send("start", limit=1)
    assert argument_worker.tick(runtime) and argument_worker.tick(runtime)
    run = latest()
    fail(
        lead,
        url + "/practice",
        {
            "session": run["id"],
            "revision": run["revision"],
            "confirmed": True,
            "action": "followup",
        },
        422,
        source["revision"],
    )
    send("review", confirmed=True)
    assert argument_worker.tick(runtime)
    assert latest()["calls"] == 3 and any(
        t["kind"] == "unanswered" for t in latest()["turns"]
    )


def test_revoked_before_generation(sample, runtime, monkeypatch):
    send, _latest, lead, url, source = sample
    send("start")
    monkeypatch.setenv("CASEAXIS_HEARING_GRANTS", "")
    monkeypatch.setattr(
        roles, "generate", lambda *a, **k: pytest.fail("不能在撤权后生成")
    )
    assert argument_worker.tick(runtime)
    assert "practice" not in info(lead, url)
    assert source["revision"] == info(lead, url)["revision"]
