"""并发回执、取消和模型网关的数据库联验。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from caseaxis import mining_engine as engine
from caseaxis import mining_worker as worker
from sqlalchemy import text

from database.migrate import migrate
from scripts.diagnose import check_postgres
from tests.test_case_commands import data, info
from tests.test_evidence_mining import request as command
from tests.test_org_library import make_unit, review


@pytest.fixture(scope="module")
def sample(kit, space, runtime):
    migrate(space[0], "v16_mining")
    lead, _, _, root, _, items = kit
    check_postgres(runtime)
    quotes = [
        "甲确认已收到借款人归还的人民币九万元。",
        "甲说借款人归还的九万元已经收到了。",
        "双方约定在周三下午三点讨论下一年的会议安排。",
    ]
    ids = []
    for item, quote in zip(items, quotes, strict=True):
        key = make_unit(lead, root, item, quote=quote)
        review(lead, root, item, key)
        ids.append(key)
    return lead, root + "/mining", ids


def launch(sample, mode="rules"):
    lead, base, _ = sample
    plan = info(lead, base)["plan"]
    body = {"version": plan["version"], "question": "核对还款记录", "mode": mode}
    return base + "/" + data(command(lead, base + "/start", body))["id"]


def test_two_claims_one_dispatch_and_cancel_late(sample, runtime):
    lead, _, _ = sample
    path = launch(sample)
    gate = Barrier(2)

    def claim():
        gate.wait(timeout=10)
        with runtime.db.begin() as db:
            return worker.claim(db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        batches = [job.result() for job in [pool.submit(claim), pool.submit(claim)]]
    issued = [batch for batch in batches if batch and batch[3]]
    assert len(issued) == 1
    row, sources, graph, jobs = issued[0]
    assert len(jobs) == 6
    current = info(lead, path)["run"]
    data(command(lead, path + "/cancel", {}, current["revision"]))
    late = engine.analyze(jobs[0][2], sources, graph=graph)
    with runtime.db.begin() as db:
        worker.finish(db, row.id, jobs[0], late)
    view = info(lead, path)["run"]
    assert view["state"] == "CANCELLED"
    assert all(
        b["status"] == "CANCELLED" and not b["findings"] for b in view["branches"]
    )


def test_expired_lease_cannot_override_new_attempt(sample, runtime, space):
    lead, _, _ = sample
    path = launch(sample)
    with runtime.db.begin() as db:
        row, sources, _, units = worker.claim(db)
    old = units[0]
    with space[1].begin() as db:
        db.execute(
            text("UPDATE mining_branch SET lease_until=now() WHERE id=:id"),
            {"id": old[0]},
        )
    with runtime.db.begin() as db:
        replacement = worker.claim(db)[3]
    assert len(replacement) == 1 and replacement[0][1] != old[1]
    with runtime.db.begin() as db:
        worker.finish(db, row.id, old, engine.analyze(old[2], sources))
    current = info(lead, path)["run"]
    assert all(b["status"] == "RUNNING" for b in current["branches"])
    data(command(lead, path + "/cancel", {}, current["revision"]))


def test_end_to_end_bge(sample, runtime, request):
    if not request.config.getoption("--live") or not engine.model_available():
        pytest.skip("需本机离线 BGE-M3")
    lead, _, ids = sample
    path = launch(sample, "bge")
    assert worker.tick(runtime)
    run = info(lead, path)["run"]
    branch = next(b for b in run["branches"] if b["skill"] == "C06")
    assert run["state"] == "REVIEW" and run["used"] == 6
    assert branch["engine"].startswith("bge-m3/") and branch["status"] == "FOUND"
    assert {r["id"] for f in branch["findings"] for r in f["refs"]} == set(ids[:2])
