"""显式请求后依次中断本 PoC 的三个依赖。不可并行运行。"""

import subprocess
from contextlib import contextmanager
from uuid import uuid4

import pytest
from caseaxis.runtime import ROOT
from sqlalchemy import text

from database.seeds.demo import enroll, seed
from scripts.diagnose import BUCKET, checksum, report, storage, write_object
from tests.support import CASES, Browser, prepare, reset
from tests.test_case_commands import info, new
from tests.test_case_team import add, allow


@contextmanager
def stopped(name):
    compose = [
        "docker.exe",
        "compose",
        "--env-file",
        ".local/caseaxis.env",
        "-f",
        "compose.yaml",
        "-p",
        "caseaxis-poc",
    ]
    try:
        subprocess.run(compose + ["stop", "-t", "10", name], cwd=ROOT, check=True, timeout=60)
        yield
    finally:
        subprocess.run(
            compose + ["up", "-d", "--no-deps", "--wait", "--wait-timeout", "60", name],
            cwd=ROOT,
            check=True,
            timeout=90,
        )


def test_recovery(space, runtime, request):
    if not request.config.getoption("--outages"):
        pytest.skip("仅显式运行案轴停服恢复测试")
    _, admin = space
    users = prepare(runtime, admin)
    reset(admin)
    client = storage()
    key = "checks/" + uuid4().hex
    before = write_object(client, key)
    try:
        assert report(runtime)
        with stopped("minio"):
            assert not report(runtime)
            a = Browser(runtime, users)
            result = a.login()
            assert result.status_code == 200
            rid = result.json()["request_id"]
            first = a.client.get(CASES).json()["data"]["items"][0]["id"]
            print("MinIO 中断仍可登录，案件请求成功")
        users["assistant"] = uuid4().hex
        assert enroll(admin, "assistant", users.__getitem__)
        other = Browser(runtime, users, "assistant").sign_in()
        case = new(a, "重启保留验证")
        member_id = add(a, case, "assistant", other)
        grant = allow(a, case, member_id)
        assert other.logout().status_code == 200
        previous = info(a, case)
        for name in ["postgres", "redis"]:
            with stopped(name):
                assert not report(runtime)
                res = a.client.get(CASES + "/" + first)
                assert res.status_code == 503 and "data" not in res.json()
                assert "青禾" not in res.text
                print(name, "中断时禁止访问", res.status_code, res.json()["request_id"])
            assert report(runtime)
            session = a.session()
            if session.status_code == 401:
                print("会话丢失，使用重新认证")
                a = Browser(runtime, users).sign_in()
            else:
                assert session.status_code == 200
                print(name, "恢复后会话有效")
            assert a.client.get(CASES + "/" + first).json()["data"]["id"] == first
            assert info(a, case) == previous
            rows = info(a, case + "/grants")["items"]
            assert len(rows) == 1 and rows[0]["id"] == grant["id"] and rows[0]["state"] == "active"
            assert info(a, case + "/audit")["total"] == 3
        seed(admin)
        with admin.connect() as db:
            assert (
                db.scalar(
                    text("SELECT event FROM identity_audit WHERE request_id=:id"), {"id": rid}
                )
                == "login"
            )
        assert checksum(client, key) == before
        print("重启前后校验相同", before, "审计请求", rid)
        assert a.logout().status_code == 200
    finally:
        client.remove_object(BUCKET, key)
