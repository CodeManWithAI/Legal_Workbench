"""探测账户的 PostgreSQL 并发、隔离及管道测试。全部使用独立临时库及进程替身。"""

import io
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest

from scripts import ai_probe as app


@pytest.fixture
def ledger(runtime, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB_NAME", runtime.db.url.database)
    monkeypatch.setattr(app, "LOCKS", tmp_path / "batch")
    monkeypatch.setattr(app, "BATCH", uuid4().hex)
    monkeypatch.setattr(app.pricing, "_today", lambda: app.pricing.RATE_DAY)

    def offline(*args, **kwargs):
        pytest.fail("离线测试不得启动真实网关")

    monkeypatch.setattr(app.subprocess, "Popen", offline)
    return app.ProbeLedger(runtime)


def reserve(ledger, cap):
    return ledger.reserve(
        app.policy.ROUTES[cap].model, cap, app.pricing.reserve_cny(cap)
    )


def settle(ledger, cap, call_id, *, pending=False):
    usage = {"input_tokens": 25, "output_tokens": 1, "cached_tokens": 0}
    row = app.policy.ROUTES[cap]
    result = {
        "status": "pending" if pending else "ok",
        "model": row.model,
        "call_id": call_id,
        "capability": cap,
        "outcome": "cloud",
        "request_id": "provider-request-id",
        "usage": {},
        "model_version": row.model,
        "cost": None,
        "elapsed_ms": 50,
        "sample_id": app.policy.SAMPLE_VERSION + "-" + cap,
        "error_code": "TIMEOUT" if pending else None,
    }
    if cap == "asr":
        result.update(provider_task_id="job-1", poll_count=2)
        usage = {"seconds": 4}
    if cap == "rerank":
        usage.update(output_tokens=0, documents=3)
    if cap == "ocr":
        usage["pages"] = 1
    if not pending:
        result.update(app.pricing.estimate(cap, usage), usage=usage)
    ledger.settle(call_id, result)
    return result


def test_race_restart_and_replay(runtime, ledger):
    def once(cap):
        try:
            return reserve(app.ProbeLedger(runtime), cap)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=5) as workers:
        ids = list(workers.map(once, list(app.CAPS) * 4))
    assert len({value for value in ids if value}) == 6
    rows = app.ProbeLedger(runtime).snapshot()
    report = app.summary(rows)
    assert report["reserved_cny"] == Decimal("0.054708")
    for cap, row in rows.items():
        if cap == "asr":
            ledger.checkpoint(str(row["call_id"]), "job-1")
        result = settle(ledger, cap, str(row["call_id"]))
        ledger.settle(result["call_id"], result)
        assert once(cap) is None
    report = app.summary(app.ProbeLedger(runtime).snapshot())
    assert report["used_slots"] == 6 and report["reserved_cny"] == 0
    assert report["pending_cny"] == 0 and report["estimated_cny"] > 0
    assert report["remaining_cny"] + report["estimated_cny"] == Decimal("0.10")


def test_recover_task_id_only(ledger, runtime, monkeypatch):
    for cap in app.CAPS:
        call = reserve(ledger, cap)
        if cap != "asr":
            settle(ledger, cap, call, pending=True)
    ledger.checkpoint(call, "job-1")
    old = app.ProbeLedger(runtime)
    assert old.can_resume(call, "job-1")
    assert not old.can_resume(call, "job-2")
    with pytest.raises(ValueError):
        old.checkpoint(call, "job-2")
    report = app.summary(old.snapshot())
    assert report["reserved_cny"] == 0 and report["pending_cny"] == Decimal("0.054708")
    calls = []

    def check(ledger, request):
        calls.append(request)
        assert request == ["probe", "asr", app.policy.PROBE_CONFIRM, [call, "job-1"]]
        settle(ledger, "asr", call)

    monkeypatch.setattr(app, "_invoke", check)
    assert app.run_batch(old, app.policy.PROBE_CONFIRM) == {}
    assert app.run_batch(ledger, app.policy.PROBE_CONFIRM) == {}
    assert len(calls) == 1
    assert not old.can_resume(call, "job-1")
    assert app.summary(ledger.snapshot())["estimated_cny"] == Decimal("0.000320")


def test_pending_reserves_full_cost_and_unknown_fields(ledger, monkeypatch):
    monkeypatch.setattr(app, "MAX_CNY", Decimal("0.044304"))
    call_id = reserve(ledger, "L3")
    settle(ledger, "L3", call_id, pending=True)
    assert app.summary(ledger.snapshot())["remaining_cny"] == Decimal("0.01")
    with pytest.raises(ValueError):
        ledger.reserve("glm-5.3-flashx-legal", "L1", Decimal("0.01"))
    reserve(ledger, "L1")
    with pytest.raises(ValueError):
        reserve(ledger, "L0")
    with pytest.raises(ValueError):
        reserve(ledger, "L3")
    assert app.summary(ledger.snapshot())["pending_cny"] == Decimal("0.034304")
    result = settle(ledger, "L3", call_id)
    for invalid in (
        {"cost": "0.000000"},
        {"usage": dict(result["usage"], extra="private")},
        {"request_id": "url?secret"},
        {"model": "other"},
    ):
        with pytest.raises(ValueError):
            ledger.settle(call_id, result | invalid)
    assert "private" not in json.dumps(app.summary(ledger.snapshot()), default=str)


def test_no_database_or_marker_reset(ledger, runtime, tmp_path, monkeypatch):
    reserve(ledger, "L0")
    monkeypatch.setattr(app, "BATCH", uuid4().hex)
    with pytest.raises(ValueError):
        reserve(app.ProbeLedger(runtime), "L0")
    monkeypatch.setattr(app, "LOCKS", tmp_path / "other")
    reserve(ledger, "L1")
    monkeypatch.setattr(app, "LOCKS", tmp_path / "empty")
    with pytest.raises(ValueError):
        reserve(ledger, "L1")
    monkeypatch.setattr(app, "DB_NAME", "caseaxis")
    with pytest.raises(ValueError):
        app.ProbeLedger(runtime)
    with pytest.raises(ValueError), app.open_batch(create=True):
        pytest.fail("不得触及业务库")


def test_two_independent_business_processes(runtime, tmp_path):
    """真实启动两个业务进程争用同一声明。不启动供应商适配器。"""
    source = """
import sys
from pathlib import Path
from scripts import ai_probe as a
a.DB_NAME, a.BATCH, folder = sys.argv[1:]
assert a.DB_NAME.startswith('caseaxis_test_') and a.DB_NAME != 'caseaxis_test_ai_probe'
a.LOCKS = Path(folder)
a.pricing._today = lambda: a.pricing.RATE_DAY
ledger = a.ProbeLedger(a.Runtime(a.DB_NAME))
try:
    ledger.reserve(a.policy.ROUTES['L0'].model,'L0',a.pricing.reserve_cny('L0'))
    print('reserved')
except ValueError:
    print('blocked')
"""
    args = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        "-c",
        source,
        runtime.db.url.database,
        uuid4().hex,
        str(tmp_path / "isolated"),
    ]
    env = app._env() | {
        "PYTHONPATH": os.pathsep.join(
            (str(app.ROOT), str(app.ROOT / "apps/business-api"))
        )
    }

    def once():
        result = subprocess.run(
            args,
            check=True,
            timeout=90,
            cwd=app.ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(once), pool.submit(once)
        assert sorted([first.result(), second.result()]) == ["blocked", "reserved"]
    assert once() == "blocked"


def test_confirmation_before_creation(ledger):
    for args in (
        ["probe"],
        ["probe", "-Approval", "no"],
        ["probe", "-Approval", app.policy.PROBE_CONFIRM, "other"],
    ):
        assert app.main(args) == 2
    with pytest.raises(ValueError):
        app.run_batch(ledger, "other")
    assert not app.LOCKS.exists()


def test_pipe_rejects_other_model_and_no_business_secrets(ledger, monkeypatch):
    monkeypatch.setenv("PG_PASSWORD", "db-secret")
    monkeypatch.setenv("ZAI_API_KEY", "supplier-secret")
    monkeypatch.setenv("PYTHONPATH", "somewhere")
    assert not {"PG_PASSWORD", "ZAI_API_KEY", "PYTHONPATH"} & set(app._env())
    sent = io.StringIO()
    messages = [
        ["reserve", "glm-5.4", "L3", "0.034304"],
        ["checkpoint", "call", "job"],
        ["done", {"capability": "L0", "error_code": "BATCH_OR_BUDGET_DENIED"}],
    ]
    received = io.StringIO("".join(json.dumps(msg) + "\n" for msg in messages))
    request = ["probe", "L0", app.policy.PROBE_CONFIRM, None]
    assert app._rpc(ledger, request, received, sent) == "BATCH_OR_BUDGET_DENIED"
    assert [json.loads(s) for s in sent.getvalue().splitlines()] == [
        request,
        ["denied"],
        ["denied"],
    ]
    assert not ledger.snapshot()
