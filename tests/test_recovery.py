"""显式请求后依次中断本次专用的三个依赖，演示容器不参与。"""

import os
import subprocess
from contextlib import contextmanager
from uuid import uuid4

import pytest
from caseaxis.runtime import CFG, ROOT
from sqlalchemy import text

from database.seeds.demo import enroll, seed
from scripts.diagnose import BUCKET, checksum, report, storage, write_object
from tests.support import CASES, Browser, reset
from tests.test_case_commands import info, new
from tests.test_case_team import add, allow


@pytest.fixture(scope="module", autouse=True)
def recovery_stack(request):
    """独立端口、凭据和数据卷，仅本模块使用。测试结束清除本次合成数据。"""
    if not request.config.getoption("--outages"):
        pytest.skip("仅 --outages 启动专用停服恢复环境")
    from cryptography.fernet import Fernet

    from tests.conftest import free_port

    project = "caseaxis-recovery-" + uuid4().hex
    settings = {
        k: uuid4().hex
        for k in (
            "PG_ADMIN",
            "PG_PASSWORD",
            "CACHE_PASSWORD",
            "S3_ADMIN",
            "S3_PASSWORD",
            "INTAKE_PASSWORD",
        )
    }
    settings["MASTER_KEY"] = Fernet.generate_key().decode()
    for port in ("S3_PORT", "CONSOLE_PORT", "PG_PORT", "CACHE_PORT"):
        value = str(free_port())
        while value in settings.values():
            value = str(free_port())
        settings[port] = value

    def compose(*args):
        if not project.startswith("caseaxis-recovery-") or len(project) != 50:
            raise ValueError("测试工程名不正确")
        subprocess.run(
            [
                "docker.exe",
                "compose",
                "--env-file",
                ".env.example",
                "-f",
                "compose.yaml",
                "-p",
                project,
                *args,
            ],
            cwd=ROOT,
            check=True,
            timeout=120,
            env={**os.environ, **settings},
        )

    with pytest.MonkeyPatch.context() as patch:
        for key, value in settings.items():
            patch.setitem(CFG, key, value)
        try:
            compose(
                "up",
                "-d",
                "--wait",
                "--wait-timeout",
                "75",
                "postgres",
                "redis",
                "minio",
            )
            compose("run", "--rm", "--no-deps", "bucket")
            yield compose
        finally:
            compose("down", "--volumes")


@contextmanager
def stopped(compose, name):
    try:
        compose("stop", "-t", "10", name)
        yield
    finally:
        compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "60", name)


def test_recovery(space, runtime, recovery_stack, users):
    _, admin = space
    reset(admin)
    client = storage()
    key = "checks/" + uuid4().hex
    before = write_object(client, key)
    try:
        assert report(runtime)
        with stopped(recovery_stack, "minio"):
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
            with stopped(recovery_stack, name):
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
            assert (
                len(rows) == 1
                and rows[0]["id"] == grant["id"]
                and rows[0]["state"] == "active"
            )
            assert info(a, case + "/audit")["total"] == 3
        seed(admin)
        with admin.connect() as db:
            assert (
                db.scalar(
                    text("SELECT event FROM identity_audit WHERE request_id=:id"),
                    {"id": rid},
                )
                == "login"
            )
        assert checksum(client, key) == before
        print("重启前后校验相同", before, "审计请求", rid)
        assert a.logout().status_code == 200
    finally:
        client.remove_object(BUCKET, key)


def test_intake_storage_restart(users, runtime, recovery_stack):
    from caseaxis.worker import process_one

    from tests.test_intake_flow import FILES, manifest, prepared, submit

    b = Browser(runtime, users).sign_in()
    c = new(b)
    path, items = prepared(b, c, manifest(b, FILES[:1]), FILES[:1])
    submit(b, path)
    assert process_one(runtime)
    before = info(b, path)["items"][0]
    assert before["state"] == "ACCEPTED"
    url = items[0] + "/original?file_version_id=" + before["file_version_id"]
    assert b.client.get(url).content == FILES[0][1]
    with stopped(recovery_stack, "minio"):
        assert b.client.get(url).status_code == 503
        assert info(b, path)["items"][0] == before
    assert b.client.get(url).content == FILES[0][1]
    assert info(b, path)["items"][0] == before
