import socket
import time
from uuid import uuid4

import pytest
from caseaxis.runtime import Runtime, database
from playwright.sync_api import sync_playwright
from sqlalchemy import text

from database.migrate import migrate
from database.seeds.demo import PEOPLE, enroll, seed
from scripts.serve import services, wait_port
from tests.support import Browser, prepare, reset


@pytest.fixture(scope="module")
def space():
    name = "caseaxis_test_" + uuid4().hex
    manager = database(admin=True)
    with manager.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin = database(name, True)
    try:
        with admin.begin() as c:
            c.execute(
                text(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO caseaxis_app"
                )
            )
        migrate(name)
        yield name, admin
    finally:
        admin.dispose()
        with manager.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    manager.dispose()


@pytest.fixture(scope="module")
def runtime(space):
    rt = Runtime(space[0])
    yield rt
    from caseaxis.runtime import CFG
    from caseaxis.vault import Vault

    if CFG.get("INTAKE_PASSWORD") and space[0].startswith("caseaxis_test_"):
        store = Vault(rt)
        for kind in ("parts", "pending", "isolated", "original"):
            for obj in store.client.list_objects(
                "caseaxis-lab",
                prefix=kind + "/" + space[0] + "/",
                recursive=True,
                include_version=True,
            ):
                store.remove(obj.object_name, obj.version_id)
    rt.db.dispose()
    rt.cache.close()


def pytest_addoption(parser):
    parser.addoption(
        "--live", action="store_true", help="使用真实 Chrome 运行端到端测试"
    )
    parser.addoption("--outages", action="store_true", help="显式运行容器中断演练")


@pytest.fixture(scope="module")
def users(space, runtime):
    return prepare(runtime, space[1])


@pytest.fixture
def env(space, runtime, users, monkeypatch):
    reset(space[1])
    now = [int(time.time()) + 30]
    monkeypatch.setattr(runtime, "now", lambda: now[0])
    return lambda: Browser(runtime, users), now, space[1]


@pytest.fixture(scope="module")
def accounts(space, runtime):
    admin = space[1]
    seed(admin)
    users = {key: uuid4().hex for key in PEOPLE}
    for key in users:
        assert enroll(admin, key, users.__getitem__)
    return {key: Browser(runtime, users, key).sign_in() for key in users}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def web(space, runtime, request):
    if not request.config.getoption("--live"):
        pytest.skip("通过 verify 显式运行真实浏览器")
    name, admin = space
    users = prepare(runtime, admin)
    api, port = free_port(), free_port()
    with services(name, api, port), sync_playwright() as pw:
        wait_port(api)
        wait_port(port)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        yield browser, "https://127.0.0.1:" + str(port), users, admin
        browser.close()
