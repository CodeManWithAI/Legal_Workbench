"""显式在专用 AI 联调环境验收，不改动桌面容器或桌面库。"""

import argparse
import math
import os
import socket
import time
from collections import Counter
from uuid import uuid4

from caseaxis import ai, ai_bridge
from caseaxis.runtime import Runtime
from sqlalchemy import text

from scripts import ai_stack as stack


def wait(rt, rid, goal=None, timeout=90):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        with rt.db.begin() as db:
            row = ai.run_row(db, rid)
            if goal is not None and row.completed == goal:
                return
            if row.state in ai.FINAL or row.state == "BLOCKED":
                assert row.state == "SUCCEEDED" and goal is None, (
                    row.state,
                    row.reason,
                )
                return
        time.sleep(0.15)
    raise TimeoutError(rid)


def stats(rt, ids, name):
    with rt.db.begin() as db:
        rows = db.execute(
            text("""SELECT u.id,u.run_id,r.case_id,u.pool,u.sends,u.accepted_result_id,
                   r.created_at,a.started_at,a.ended_at,u.ready_at,
                   (SELECT count(*) FROM work_result x WHERE x.unit_id=u.id) AS results,
                   (SELECT count(*) FROM invocation_log i WHERE i.unit_id=u.id) AS calls
            FROM work_unit u JOIN ai_run r ON r.id=u.run_id JOIN work_attempt a ON a.unit_id=u.id
            WHERE r.id=ANY(cast(:ids as uuid[])) ORDER BY a.started_at"""),
            {"ids": ids},
        ).all()
        assert rows and all(
            r.ended_at and r.accepted_result_id and r.results == r.sends == r.calls == 1
            for r in rows
        )
        assert len({r.id for r in rows}) == len(rows)

    def p95(data):
        return round(sorted(data)[math.ceil(len(data) * 0.95) - 1], 3)

    def at(start):
        return Counter(r.case_id for r in rows if r.started_at <= start < r.ended_at)

    peak = max((at(row.started_at) for row in rows), key=lambda c: sum(c.values()))
    delays = [(r.started_at - r.ready_at).total_seconds() for r in rows]
    elapsed = [(r.ended_at - r.created_at).total_seconds() for r in rows]
    print(
        name,
        "n",
        len(rows),
        "peak",
        sorted(peak.values()),
        "start_s",
        [round(x, 3) for x in delays[:8]],
        "wait_p95",
        p95(delays),
        "end_p95",
        p95(elapsed),
        flush=True,
    )
    return rows, sorted(peak.values())


def ordinary(rt):
    ids = [ai_bridge.synthetic(rt, "pools")["run_id"] for _ in range(5)]
    for rid in ids:
        wait(rt, rid)
    rows, _ = stats(rt, ids, "stable")
    assert len(rows) == 25
    ocr = next(r for r in rows if r.pool == "parse:ocr")
    audio = next(r for r in rows if r.pool == "parse:asr" and r.run_id == ocr.run_id)
    print(
        "ocr_first",
        ocr.ended_at < audio.ended_at,
        "asr_s",
        (audio.ended_at - audio.started_at).total_seconds(),
        flush=True,
    )
    assert ocr.ended_at < audio.ended_at


def outages(rt):
    # 仅操作 caseaxis-ai-lab。服务恢复后按原编号核对，不重交任务。
    for target in ("asr", "cache", "rabbit"):
        try:
            stack.compose(True, "stop", "-t", "10", target, capture=True)
            rid = ai_bridge.synthetic(rt, "pools")["run_id"]
            print("offline", target, rid, flush=True)
            if target == "asr":
                wait(rt, rid, 4)
                with rt.db.begin() as db:
                    assert (
                        db.scalar(
                            text("""SELECT pool FROM work_unit WHERE run_id=:r
                                  AND state!='SUCCEEDED'"""),
                            {"r": rid},
                        )
                        == "parse:asr"
                    )
            elif target == "cache":
                wait(rt, rid)
            else:
                time.sleep(4)
                with rt.db.begin() as db:
                    assert ai.run_row(db, rid).completed == 0
        finally:
            stack.compose(True, "up", "-d", "--wait", target, capture=True)
        wait(rt, rid, timeout=160)
        _, peak = stats(rt, [rid], target)
        if target == "cache":
            assert peak == [1]


def switch_to_eight(rt):
    import ssl

    import httpx2
    from caseaxis.runtime import ROOT

    from scripts.serve import services, wait_port
    from tests.conftest import free_port

    api, web = free_port(), free_port()
    tls = ssl.create_default_context(cafile=str(ROOT / ".local/localhost.cer"))
    with (
        services(rt.db.url.database, api, web) as children,
        httpx2.Client(
            base_url=f"https://127.0.0.1:{web}", verify=tls, trust_env=False, timeout=15
        ) as client,
    ):
        wait_port(web)

        def baseline():
            assert all(proc.poll() is None for proc in children)
            assert client.get("/login").status_code == 200
            assert client.get("/api/v1/auth/bootstrap").json()["data"]["csrf_token"]
            print("workbench ready", flush=True)

        baseline()
        restart(rt, baseline)
        baseline()


def restart(rt, baseline):
    stack.shutdown(True, False)
    assert not stack.status_of(True)
    assert not stack.check(True)
    baseline()
    _, cfg = stack.config(True)
    with socket.socket() as owner:
        owner.bind(("127.0.0.1", int(cfg["AI_BRIDGE_PORT"])))
        owner.listen()
        try:
            stack.launch(True, 8)
        except OSError:
            print("conflict: preserved listener", flush=True)
            assert owner.getsockname()[1] == int(cfg["AI_BRIDGE_PORT"])
        else:
            raise AssertionError("foreign listener")
    start = time.monotonic()
    stack.launch(True, 8)
    run = ai_bridge.synthetic(rt, "pools")["run_id"]
    wait(rt, run)
    print("restart_to_result_s", round(time.monotonic() - start, 2), flush=True)
    stats(rt, [run], "restart")


def competing(rt, cache):
    from caseaxis.runtime import database

    from tests.test_ai_storage import create

    engine = database(stack.location(True)[0], True)
    try:
        with engine.begin() as db:
            who = create(db)
    finally:
        engine.dispose()
    key = rt.prefix + "ai:ceiling"
    cache.set(key, 0, ex=45)
    try:
        runs = [ai_bridge.synthetic(rt, "six")["run_id"]]
        with rt.db.begin() as db:
            runs.append(ai.submit(db, *who[:2], "six", 1, uuid4(), uuid4())["run_id"])
        for _ in range(100):
            with rt.db.begin() as db:
                if (
                    db.scalar(
                        text("""SELECT count(*) FROM ai_outbox o JOIN work_unit u ON u.id=o.unit_id
                       WHERE u.run_id=ANY(cast(:ids as uuid[])) AND o.state='relayed'"""),
                        {"ids": runs},
                    )
                    == 12
                ):
                    break
            time.sleep(0.25)
        else:
            raise TimeoutError("relayed")
    finally:
        cache.delete(key)
    for rid in runs:
        wait(rt, rid)
    assert stats(rt, runs, "compete")[1] == [4, 4]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "phase", choices=["two", "outages", "switch", "eight", "stable"]
    )
    args = parser.parse_args()
    info = stack.status_of(True)
    if not info:
        raise SystemExit("请先启动 AI lab")
    os.environ["CASEAXIS_AI_FIXTURES"] = "1"
    rt = Runtime(stack.location(True)[0])
    cache = stack.isolated_cache(stack.config(True)[1])
    try:
        with rt.db.begin() as db:
            assert (
                db.scalar(text("SELECT current_database()")) == "caseaxis_test_ai_lab"
            )
            assert not db.scalar(
                text("SELECT count(*) FROM work_attempt WHERE ended_at IS NULL")
            )
        if args.phase in ("two", "eight"):
            slots = 2 if args.phase == "two" else 8
            assert info["slots"] == slots
            stack.launch(True, slots)
            assert stack.status_of(True)["pid"] == info["pid"]
            rid = ai_bridge.synthetic(rt, "six")["run_id"]
            wait(rt, rid)
            assert stats(rt, [rid], args.phase)[1] == [min(slots, 6)]
            if slots == 8:
                competing(rt, cache)
        elif args.phase == "outages":
            outages(rt)
        elif args.phase == "switch":
            switch_to_eight(rt)
        elif args.phase == "stable":
            ordinary(rt)
    finally:
        cache.close()
        rt.db.dispose()
        rt.cache.close()


if __name__ == "__main__":
    main()
