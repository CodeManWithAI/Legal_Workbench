import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from caseaxis import ai
from caseaxis import ai_bridge as bridge
from caseaxis import ai_dispatch as d
from caseaxis.protocol import Problem
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.test_ai_storage import create, start


@pytest.fixture
def who(space, monkeypatch):
    monkeypatch.setenv("CASEAXIS_AI_FIXTURES", "1")
    with space[1].begin() as db:
        return create(db)


def route(db):
    for ticket in d.outgoing(db):
        # 允许消息比发送确认更早到达。
        assert d.delivered(db, ticket["event"], ticket["pool"])
        assert not d.delivered(db, ticket["event"], ticket["pool"])
        d.confirmed(db, ticket["event"])


def complete(db, lease, reason=None):
    spec = d.begin(db, lease)
    assert spec and not d.begin(db, lease)
    response = {
        "call": spec["call"],
        "model": spec["model"],
        "reason": reason,
        "usage": {"input_tokens": 10},
        "elapsed_ms": 12,
    }
    assert d.finish(db, lease, response)
    assert not d.finish(db, lease, response)
    return response


def test_slots(runtime, who):
    with runtime.db.begin() as db:
        rid = start(db, who, "six")
        route(db)
        pending = [d.claim(db, 2) for _ in range(2)]
        assert all(pending) and not d.claim(db, 2)
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM work_unit WHERE run_id=:r AND state='QUEUED'"
                ),
                {"r": rid},
            )
            == 4
        )
        for i in range(6):
            complete(db, pending.pop(0), "QUALITY" if i == 3 else None)
            if i < 4:
                pending.append(d.claim(db, 2))
        run = ai.run_row(db, rid)
        assert (run.state, run.completed, run.failed) == ("PARTIAL_SUCCESS", 5, 1)
        assert db.scalar(text("SELECT count(*) FROM ai_dead_letter")) == 1
        summary = ai.usage(db, who[0]["firm"], *who[1:])
        assert summary["reserved"] == summary["settled"] == "0.000000"
        assert len([e for e in summary["entries"] if e["event"] == "usage"]) == 6


def test_competing(space, runtime, who):
    with space[1].begin() as db:
        other = create(db)
    with runtime.db.begin() as db:
        a, bid = start(db, who, "six"), start(db, other, "six")
        route(db)
        leases = [d.claim(db) for _ in range(8)]
        assert all(leases) and not d.claim(db)
        for rid in (a, bid):
            assert (
                db.scalar(
                    text(
                        "SELECT count(*) FROM work_unit WHERE run_id=:r AND state='RUNNING'"
                    ),
                    {"r": rid},
                )
                == 4
            )
        for lease in leases:
            complete(db, lease)
        for _ in range(4):
            complete(db, d.claim(db))
        assert not d.claim(db)


def test_waiting_and_priority():
    now = datetime.now(UTC)

    def item(priority, wait=0, case=1):
        return SimpleNamespace(
            priority=priority,
            ready_at=now - timedelta(seconds=wait),
            shard=1,
            firm_id=2,
            case_id=case,
        )

    high = item(0)
    late = item(3, 61)
    assert d.choose([high, item(1)], [], now, {}, {}) == high
    assert d.choose([high, late], [], now, {}, {}) == late
    assert d.choose([high], [high] * 4, now, {}, {}) == high
    assert d.choose([high], [high], now, {}, {"2": 1}) is None


def test_restart_chain_and_lease(runtime, who):
    with runtime.db.begin() as db:
        rid = start(db, who, "chain")
        ticket = d.outgoing(db)[0]
        assert not d.outgoing(db)
        db.execute(
            text("UPDATE ai_outbox SET due_at=now() WHERE id=:e"),
            {"e": ticket["event"]},
        )
        assert d.outgoing(db) == [ticket]
        d.confirmed(db, ticket["event"])
        db.execute(
            text("UPDATE ai_outbox SET due_at=now() WHERE id=:e"),
            {"e": ticket["event"]},
        )
        route(db)
        old = d.claim(db)
        assert d.heartbeat(db, old) and not d.claim(db)
        db.execute(
            text("UPDATE work_attempt SET lease_until=now() WHERE lease_id=:l"),
            {"l": old},
        )
        assert d.recover(db) == 1 and d.recover(db) == 0 and not d.heartbeat(db, old)
        db.execute(text("UPDATE ai_outbox SET due_at=now() WHERE state='ready'"))
        route(db)
        assert not d.begin(db, old)
        complete(db, d.claim(db))
        route(db)
        complete(db, d.claim(db))
        assert ai.run_row(db, rid).state == "SUCCEEDED"


def test_budget_guard_after_claim(runtime, who):
    from caseaxis import ai_billing as billing

    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, who))
        route(db)
        lease = d.claim(db)
        billing.adjust(db, run, "depleted", "release")
        assert not d.begin(db, lease)
        assert ai.run_row(db, run.id).reason == "BUDGET"
        assert not db.scalar(
            text("SELECT count(*) FROM invocation_log WHERE run_id=:r"), {"r": run.id}
        )


def test_preheat_without_call(runtime, who):
    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, who, "local"))
        route(db)
        lease = d.claim(db)
        assert d.ready(db, lease) == "local"
        assert d.heartbeat(db, lease)
        assert not d.begin(db, lease, version="missing")
        assert ai.run_row(db, run.id).reason == "CONFIG"
        assert not db.scalar(
            text("SELECT count(*) FROM invocation_log WHERE run_id=:r"), {"r": run.id}
        )
        assert (
            db.scalar(
                text("SELECT sends FROM work_unit WHERE run_id=:r"), {"r": run.id}
            )
            == 0
        )


def test_original_membership_lost_at_start(space, runtime, who):
    with runtime.db.begin() as db:
        rid = start(db, who)
        route(db)
        lease = d.claim(db)
    with space[1].begin() as db:
        db.execute(
            text("UPDATE case_member SET active=false WHERE id=:m"), {"m": who[2]}
        )
    with runtime.db.begin() as db:
        assert not d.ready(db, lease) and not d.begin(db, lease)
        assert ai.run_row(db, rid).reason == "REVOKED"
        assert not db.scalar(
            text("SELECT count(*) FROM invocation_log WHERE run_id=:r"), {"r": rid}
        )


@pytest.mark.parametrize("stop", ["revoke", "version", "cancel"])
def test_late_result(runtime, who, stop):
    with runtime.db.begin() as db:
        r = ai.run_row(db, start(db, who))
        route(db)
        lease = d.claim(db)
        spec = d.begin(db, lease)
        if stop == "cancel":
            ai.control(
                db,
                *who[:2],
                r.id,
                "cancel",
                ai.run_row(db, r.id).revision,
                uuid4(),
                uuid4(),
            )
        else:
            condition = "active=false" if stop == "revoke" else "input_version=2"
            db.execute(text(f"UPDATE ai_run SET {condition} WHERE id=:r"), {"r": r.id})
        report = {
            "call": spec["call"],
            "model": spec["model"],
            "reason": None,
            "usage": {"calls": 1},
            "elapsed_ms": 12,
        }
        assert not d.finish(db, lease, report)
        assert not d.finish(db, lease, report)
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM usage_entry WHERE call_id=:c AND event='usage'"
                ),
                {"c": spec["call"]},
            )
            == 1
        )
        assert not db.scalar(
            text(
                "SELECT count(*) FROM work_unit WHERE run_id=:id AND accepted_result_id IS NOT NULL"
            ),
            {"id": r.id},
        )
        assert not d.claim(db)
        assert ai.run_row(db, r.id).state in ("CANCELLED", "BLOCKED")


def test_internal_contract(runtime):
    cfg = {"AI_SERVICE_KEY": uuid4().hex, "AI_GATEWAY_KEY": uuid4().hex}
    client = TestClient(bridge.application(runtime, cfg, 2))
    h = {
        "X-Version": "1",
        "X-Time": str(int(time.time())),
        "X-Request": str(uuid4()),
        "X-Service": "SERVICE",
        "Authorization": "Bearer " + cfg["AI_SERVICE_KEY"],
    }

    def call(action, body, **headers):
        return client.post(
            "/control/" + action, headers={**h, **headers}, json=body
        ).status_code

    assert call("ping", {}, Authorization="") == 403
    assert call("ping", {}, **{"X-Time": "0"}) == 400
    assert call("ping", {"actor": "lead"}) == 400
    assert call("begin", {"lease": str(uuid4())}) == 400
    assert call("ping", {}, **{"X-Service": "GATEWAY"}) == 403
    assert call("ping", {}, **{"X-Version": "2"}) == 400
    assert call("delivered", {"pool": "other", "event": str(uuid4())}) == 400
    assert (
        call(
            "finish",
            {"lease": str(uuid4()), "report": {"raw": "denied"}},
            **{
                "X-Service": "GATEWAY",
                "Authorization": "Bearer " + cfg["AI_GATEWAY_KEY"],
            },
        )
        == 400
    )
    assert call("ping", {}) == 200 and call("ping", {}) == 400


def test_dependency_failure(runtime, who):
    with runtime.db.begin() as db:
        rid = start(db, who, "chain")
        route(db)
        complete(db, d.claim(db), "QUALITY")
        run = ai.run_row(db, rid)
        assert (run.state, run.reason) == ("BLOCKED", "DEPENDENCY")
        assert not d.outgoing(db) and not d.claim(db)
        with pytest.raises(Problem):
            ai.control(db, *who[:2], rid, "resume", run.revision, uuid4(), uuid4())
        assert (
            ai.control(db, *who[:2], rid, "cancel", run.revision, uuid4(), uuid4())[
                "state"
            ]
            == "CANCELLED"
        )


def test_resource_block(runtime, who):
    with runtime.db.begin() as db:
        rid = start(db, who, "local")
        route(db)
        complete(db, d.claim(db), "CONFIG")
        run = ai.run_row(db, rid)
        assert (run.state, run.reason) == ("BLOCKED", "CONFIG")
        assert not db.scalar(
            text("""SELECT count(*) FROM ai_dead_letter d JOIN work_unit u
                         ON d.unit_id=u.id WHERE u.run_id=:r"""),
            {"r": rid},
        )
        ai.control(db, *who[:2], rid, "resume", run.revision, uuid4(), uuid4())
        route(db)
        complete(db, d.claim(db))
        assert ai.run_row(db, rid).state == "SUCCEEDED"


def test_cache_ceiling(runtime, who):
    key = runtime.prefix + "ai:"
    try:
        runtime.cache.set(key + "ceiling", 2, ex=12)
        assert bridge.capacity(runtime, 8, 1) == 2
        assert runtime.cache.get(key + "active") == "1"
        runtime.cache.set(key + "ceiling", 30, ex=12)
        assert bridge.capacity(runtime, 8, 3) == 8
    finally:
        runtime.cache.delete(key + "ceiling", key + "active")


def test_unstarted_leases_do_not_consume_retries(runtime, who):
    with runtime.db.begin() as db:
        rid = start(db, who)
        for index in range(5):
            route(db)
            lease = d.claim(db)
            if index < 3:
                db.execute(
                    text("UPDATE work_attempt SET lease_until=now() WHERE lease_id=:l"),
                    {"l": lease},
                )
                assert d.recover(db) == 1
            else:
                complete(db, lease, "UNAVAILABLE")
            db.execute(text("UPDATE ai_outbox SET due_at=now() WHERE state='ready'"))
        route(db)
        complete(db, d.claim(db))
        assert (
            db.scalar(text("SELECT sends FROM work_unit WHERE run_id=:id"), {"id": rid})
            == 3
        )
        assert ai.run_row(db, rid).state == "SUCCEEDED"
