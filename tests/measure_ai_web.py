"""单独运行 pytest -s tests/measure_ai_web.py。只输出耗时、样本数和软件版本。"""

import ssl
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from math import ceil
from threading import Barrier
from time import perf_counter

import httpx2 as httpx
from caseaxis.runtime import ROOT
from sqlalchemy import text

from scripts.serve import services, wait_port
from tests.conftest import free_port
from tests.test_ai_web_api import isolated_run

ROUNDS = 25


def duration(start):
    return (perf_counter() - start) * 1000


def login(client, password):
    start = perf_counter()
    response = client.get("/api/v1/auth/bootstrap")
    bootstrap = duration(start)
    assert response.status_code == 200
    token = response.json()["data"]["csrf_token"]
    start = perf_counter()
    signed = client.post(
        "/api/v1/auth/login",
        headers={"X-CSRF-Token": token},
        json={"login_key": "lead", "password": password},
    )
    elapsed = duration(start)
    assert signed.status_code == 200
    return bootstrap, elapsed


def p95(values):
    return sorted(values)[ceil(len(values) * 0.95) - 1]


def test_ordinary_api(space, users, monkeypatch):
    name, admin = space
    assert name.startswith("caseaxis_test_")
    monkeypatch.delenv("CASEAXIS_AI_FIXTURES", raising=False)
    with admin.connect() as db:
        cid = db.execute(text("SELECT id FROM case_file")).scalar_one()
        print(
            "PostgreSQL",
            db.scalar(text("SHOW server_version")).split()[0],
        )
    case = "/api/v1/cases/" + str(cid)
    run_id = isolated_run(admin, case)
    routes = {
        "案件列表": "/api/v1/cases",
        "案件详情": case,
        "成员名单": case + "/members",
        "最近操作": case + "/audit?limit=5",
        "任务列表": case + "/ai-runs",
        "任务快照": case + "/ai-runs/" + run_id,
        "用量查询": case + "/ai-usage",
    }
    tls = ssl.create_default_context(cafile=str(ROOT / ".local" / "localhost.cer"))
    api, web = free_port(), free_port()

    def checks(client):
        data = {}
        for key, path in routes.items():
            start = perf_counter()
            response = client.get(path)
            data[key] = duration(start)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            body = response.json()["data"]
            if key == "任务列表":
                assert body["total"] == 1
            if key == "任务快照":
                assert body["run_id"] == run_id
        return data

    start = perf_counter()
    with services(name, api, web), ExitStack() as stack:
        wait_port(web)
        print(f"API 和 Vite 端口就绪 {duration(start):.1f} ms")
        clients = [
            stack.enter_context(
                httpx.Client(
                    base_url=f"https://127.0.0.1:{web}",
                    trust_env=False,
                    verify=tls,
                    timeout=10,
                )
            )
            for _ in range(2)
        ]
        first, auth = login(clients[0], users["lead"])
        print(f"首次引导 {first:.1f} ms，登录 {auth:.1f} ms")
        cold = checks(clients[0])
        login(clients[1], users["lead"])
        checks(clients[1])

        barrier = Barrier(2, timeout=15)

        def measure(client):
            collected = []
            for _ in range(ROUNDS):
                barrier.wait()
                collected.append(checks(client))
            return collected

        samples = defaultdict(list)
        start = perf_counter()
        with ThreadPoolExecutor(max_workers=2) as ex:
            for group in ex.map(measure, clients):
                for record in group:
                    for key, value in record.items():
                        samples[key].append(value)
        seconds = duration(start) / 1000
        all_times = []
        for key, values in samples.items():
            all_times.extend(values)
            print(
                f"{key} 首次 {cold[key]:.1f} n={len(values)} P95 {p95(values):.1f} max {max(values):.1f}"
            )
        print(
            f"稳定运行 {seconds:.2f}s n={len(all_times)} P95 {p95(all_times):.1f} max {max(all_times):.1f}"
        )
        assert len(all_times) == 2 * ROUNDS * len(routes)
        assert p95(all_times) <= 500
