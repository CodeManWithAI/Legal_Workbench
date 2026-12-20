"""独立数据库中的调用与费用回执。不同环境都只构造记录，不运行网关或模型。"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest
from caseaxis import ai
from caseaxis import ai_billing as bill
from caseaxis.protocol import Problem
from psycopg.types.json import Jsonb
from sqlalchemy import text

from tests.test_ai_storage import create, start


@pytest.fixture
def scope(space, monkeypatch):
    monkeypatch.setenv("CASEAXIS_AI_FIXTURES", "1")
    with space[1].begin() as db:
        return create(db)


def report(db, scope):
    data = bill.usage(db, scope[0]["firm"], *scope[1:])
    rows = data["entries"]

    def total(*events):
        return sum(
            (Decimal(item["amount"]) for item in rows if item["event"] in events),
            Decimal(0),
        )

    assert Decimal(data["settled"]) == total("settle", "confirm", "reverse")
    assert Decimal(data["pending"]) == total("pending") - total("confirm", "clear")
    assert Decimal(data["reserved"]) == total("reserve") - total(
        "settle", "confirm", "release", "clear"
    )
    assert Decimal(data["settled"]) == sum(
        map(Decimal, data["settled_by_mode"].values())
    )
    assert Decimal(data["reserved"]) >= Decimal(data["pending"]) >= 0
    return data


def physical(db, run, number, *, mode="business", ok=False, rate="0.01"):
    """一条合成物理调用记录。故意让多个尝试使用同一个工作单元。"""
    params = {
        "run": run.id,
        "n": number,
        "mode": mode,
        "outcome": "ok" if ok else "failed",
        "version": "synthetic-" + uuid4().hex,
        "tariff": Jsonb(
            {
                "provider": "fixture",
                "currency": "CNY",
                "rate": rate,
                "unit": "token",
                "excluded": "private-data",
            }
        ),
    }
    params["unit"] = db.scalar(
        text("SELECT id FROM work_unit WHERE run_id=:run LIMIT 1"), params
    )
    params["attempt"] = db.scalar(
        text("""INSERT INTO work_attempt(unit_id,attempt_no,lease_until,state,ended_at)
       VALUES(:unit,:n,now(),:outcome,now()) RETURNING id"""),
        params,
    )
    params["component"] = db.scalar(
        text("""INSERT INTO component_version(model,version,environment,tariff)
        VALUES('test-meter',:version,:mode,:tariff) RETURNING id"""),
        params,
    )
    db.execute(
        text("""INSERT INTO execution_binding(unit_id,component_id,policy,limits)
               VALUES(:unit,:component,'offline-check','{}')"""),
        params,
    )
    call = db.scalar(
        text("""INSERT INTO invocation_log(run_id,unit_id,attempt_id,component_id,
          model,mode,capability,outcome,sent_at,finished_at,elapsed_ms,provider_request_id)
          VALUES(:run,:unit,:attempt,:component,'test-meter',:mode,'L2',:outcome,now(),now(),
          12,'not-public') RETURNING call_key"""),
        params,
    )
    if ok:
        params["result"] = db.scalar(
            text("""INSERT INTO work_result(unit_id,attempt_id,digest,execution_status,quality_status)
            VALUES(:unit,:attempt,'synthetic','SUCCEEDED','PASSED') RETURNING id"""),
            params,
        )
        db.execute(
            text("UPDATE work_unit SET accepted_result_id=:result WHERE id=:unit"),
            params,
        )
    return call


def test_retry_two_paid_invocations_with_one_result(runtime, scope):
    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, scope))
        first = physical(db, run, 1)
        second = physical(db, run, 2, ok=True, rate="0.02")
        for number, call in enumerate((first, second), start=1):
            cost = Decimal("0.1") * number
            assert bill.adjust(db, run, f"invoice-{number}", "settle", cost, call)
            assert not bill.adjust(db, run, "replay", "settle", cost, call)
            assert bill.entry(
                db,
                run.id,
                f"metric-{number}",
                "usage",
                call=call,
                meter="input_tokens",
                qty=10,
            )
            assert not bill.entry(
                db,
                run.id,
                "alternate",
                "usage",
                call=call,
                meter="input_tokens",
                qty=10,
            )
        for c in (first, second):
            with pytest.raises(Problem, match=".*") as err:
                bill.adjust(db, run, "invoice-1", "settle", Decimal("0.20"), c)
            assert err.value.code == "KEY_CONFLICT"
        with pytest.raises(Problem):
            bill.entry(
                db,
                run.id,
                "alternate",
                "usage",
                call=second,
                meter="input_tokens",
                qty=11,
            )
        with pytest.raises(Problem):
            bill.adjust(db, run, "duplicate", "confirm", Decimal("0.20"), second)
        bill.adjust(db, run, "unused", "release")
        data = report(db, scope)
        assert data["settled_by_mode"] == {"business": "0.300000"}
        assert len(data["calls"]) == 2
        assert {c["outcome"] for c in data["calls"]} == {"ok", "failed"}
        assert {c["rate"] for c in data["calls"]} == {"0.01", "0.02"}
        assert all(
            c["version"] and c["unit"] == "token" and c["effective_at"]
            for c in data["calls"]
        )
        assert [c["call_id"] for c in data["calls"] if c["result_id"]] == [str(second)]
        assert len([item for item in data["entries"] if item["event"] == "settle"]) == 2
        assert "private-data" not in str(data) and "not-public" not in str(data)


def test_cancel_late_partial_charge_and_reversal(runtime, scope):
    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, scope))
        assert bill.reserve(db, run, 3)
        paid, pending = physical(db, run, 1), physical(db, run, 2)
        bill.adjust(db, run, "first", "settle", 1, paid)
        bill.adjust(db, run, "uncertain", "pending", 2, pending)
        ai.stop(db, run, "CANCELLED", "CANCELLED")
        before = report(db, scope)
        assert before["pending"] == before["reserved"] == "2.000000"
        assert before["settled"] == "1.000000"
        for account in bill.accounts(db, run):
            assert account.reserved == 2 and account.settled == 1
    with runtime.db.begin() as db:
        run = ai.run_row(db, run.id)
        assert run.state == "CANCELLED"
        assert bill.reconcile(db, run, pending, 1, {"output_tokens": 10})
        assert not bill.reconcile(db, run, pending, 1, {"output_tokens": 10})
        with pytest.raises(Problem):
            bill.reconcile(db, run, pending, 2, {"output_tokens": 10})
        data = report(db, scope)
        assert data["pending"] == data["reserved"] == "0.000000"
        assert data["settled"] == "2.000000"
        assert (
            sum(
                Decimal(e["amount"])
                for e in data["entries"]
                if e["event"] in ("release", "clear")
            )
            == 2
        )
        original = next(e for e in data["entries"] if e["event"] == "confirm")
        assert bill.reverse(db, run, original["id"])
        assert not bill.reverse(db, run, original["id"])
        with pytest.raises(Problem):
            bill.entry(
                db,
                run.id,
                "alter-reverse",
                "reverse",
                -2,
                pending,
                reversal=original["id"],
            )
        after = report(db, scope)
        assert after["settled"] == "1.000000"
        assert original in after["entries"]
        reversal = next(e for e in after["entries"] if e["event"] == "reverse")
        assert (
            reversal["reversal_of"] == original["id"]
            and Decimal(reversal["amount"]) == -1
        )
        with pytest.raises(Problem):
            bill.reverse(db, run, reversal["id"])


def test_accounting_interrupted_then_concurrent_replay(runtime, scope, monkeypatch):
    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, scope))
        call = physical(db, run, 1)
        bill.adjust(db, run, "intent", "pending", 1, call)
    metrics = {"input_tokens": 7, "output_tokens": 3}
    with runtime.db.begin() as db:
        original = bill.entry

        def failed(*args, **kwargs):
            posted = original(*args, **kwargs)
            if kwargs.get("meter") == "output_tokens":
                raise RuntimeError("模拟用量入账中断")
            return posted

        with monkeypatch.context() as ctx:
            ctx.setattr(bill, "entry", failed)
            with pytest.raises(RuntimeError):
                bill.reconcile(db, run, call, "0.15", metrics)
        data = report(db, scope)
        assert data["pending"] == "1.000000" and data["settled"] == "0.000000"
        assert len(data["entries"]) == 2

    def replay(_):
        with runtime.db.begin() as db:
            return bill.reconcile(db, run, call, "0.15", metrics)

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(replay, range(3))) == 1
    with runtime.db.begin() as db:
        data = report(db, scope)
        assert data["settled"] == "0.150000" and data["pending"] == "0.000000"
        assert len(data["calls"]) == 1
        assert (
            db.scalar(
                text("SELECT usage FROM invocation_log WHERE call_key=:id"),
                {"id": call},
            )
            == metrics
        )
        with pytest.raises(Problem):
            bill.reconcile(
                db, run, call, "0.15", {"input_tokens": 7, "output_tokens": 8}
            )
        assert len([r for r in data["entries"] if r["event"] == "usage"]) == 2
        assert all(record["call_id"] in (None, str(call)) for record in data["entries"])


def test_call_cannot_spend_another_calls_pending(runtime, scope):
    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, scope))
        first, second = physical(db, run, 1), physical(db, run, 2)
        bill.adjust(db, run, "one", "pending", "0.4", first)
        bill.adjust(db, run, "two", "pending", "0.6", second)
        for amount, metrics in [
            (None, {}),
            ("0.1", {"prompt": 42}),
            ("0.2", {"texts": False}),
        ]:
            with pytest.raises(ValueError):
                bill.reconcile(db, run, first, amount, metrics)
        assert report(db, scope)["pending"] == "1.000000"
        with pytest.raises(Problem):
            bill.reconcile(db, run, first, "0.6", {})
        with pytest.raises(Problem):
            bill.adjust(db, run, "unscoped", "clear", "0.6")
        bill.reconcile(db, run, second, 0, {})
        assert report(db, scope)["pending"] == "0.400000"
        bill.reconcile(db, run, first, "0.3", {})
        assert report(db, scope)["pending"] == "0.000000"
        other = ai.run_row(db, start(db, scope))
        with pytest.raises(Problem):
            bill.adjust(db, other, "not-ours", "settle", "0.3", first)
        assert report(db, scope)["settled"] == "0.300000"


def test_modes_local_resources_and_no_adoption(runtime, scope):
    with runtime.db.begin() as db:
        empty = report(db, scope)
        assert empty["adoption"]["cost_per_finding"] is None
        assert empty["adoption"]["status"] == "not_connected"
        assert not empty["entries"] and not empty["tasks"] and not empty["calls"]
        run = ai.run_row(db, start(db, scope))
        fake = physical(db, run, 1, mode="simulation")
        actual = physical(db, run, 2, mode="synthetic", rate="0.000001")
        local = physical(db, run, 3, mode="local", rate="0")
        bill.adjust(db, run, "demo", "settle", "0.4", fake)
        bill.adjust(db, run, "charged", "settle", "0.000008", actual)
        with pytest.raises(Problem):
            bill.adjust(db, run, "local", "settle", "0.1", local)
        values = {
            "input_tokens": 12,
            "cached_tokens": 8,
            "output_tokens": 4,
            "pages": 1,
            "seconds": 2.25,
            "documents": 3,
            "batch_size": 4,
            "rss_bytes": 5000,
            "cpu": 1,
        }
        for meter, qty in values.items():
            call = local if meter in ("batch_size", "rss_bytes", "cpu") else actual
            bill.entry(db, run.id, meter, "usage", call=call, meter=meter, qty=qty)
        data = report(db, scope)
        assert data["settled_by_mode"] == {
            "simulation": "0.400000",
            "synthetic": "0.000008",
            "local": "0.000000",
        }
        assert (
            sum(Decimal(e["amount"]) for e in data["entries"] if e["event"] == "usage")
            == 0
        )
        assert {
            e["meter"]: float(e["quantity"])
            for e in data["entries"]
            if e["event"] == "usage"
        } == values
        assert data["tasks"][0]["available"] == "9.000000"
        assert len(data["calls"]) == 3 and data["adoption"] == empty["adoption"]
        local_detail = next(c for c in data["calls"] if c["mode"] == "local")
        assert local_detail["unavailable"] == {"peak_cuda_bytes": "本次仅使用 CPU"}


def test_scope_filters_before_sum_and_does_not_include_probe(space, runtime, scope):
    with space[1].begin() as db:
        other = create(db)
        extra = db.scalar(
            text("""INSERT INTO case_file(firm_id,case_no,title,case_type,stage,status,lead_id)
            VALUES(:firm,'A-2','另一合成案件','民事','一审','办理中',:mid) RETURNING id"""),
            scope[0],
        )
        member = db.scalar(
            text("""INSERT INTO case_member(firm_id,case_id,membership_id,is_lead,case_role)
            VALUES(:firm,:c,:mid,true,'lead') RETURNING id"""),
            {**scope[0], "c": extra},
        )
    with runtime.db.begin() as db:
        ours = ai.run_row(db, start(db, scope))
        same = scope[0], extra, member
        start(db, same, "six")
        start(db, other)
        db.execute(
            text("""INSERT INTO ai_probe(batch,model,capability,call_id,upper_bound,cost,outcome)
              VALUES ('offline-duplicate','other','demo',gen_random_uuid(),1,1,'ok')""")
        )
        by_case = report(db, scope)
        assert by_case["reserved"] == "1.000000" and by_case["settled"] == "0.000000"
        assert report(db, same)["reserved"] == "6.000000"
        assert not bill.usage(db, scope[0]["firm"], scope[1], member)["entries"]
        assert not bill.usage(db, other[0]["firm"], *scope[1:])["tasks"]
        assert {item["run_id"] for item in by_case["entries"]} == {str(ours.id)}
        db.execute(
            text("UPDATE ai_run SET expires_at=now()-interval '1 second' WHERE id=:r"),
            {"r": ours.id},
        )
        expired = report(db, scope)
        assert not expired["entries"] and not expired["tasks"] and not expired["calls"]
        assert expired["reserved"] == "0.000000"
