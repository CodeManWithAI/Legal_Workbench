import time
from uuid import uuid4

import pytest
from caseaxis.runtime import Runtime, database
from sqlalchemy import text

from database.migrate import migrate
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
    rt.db.dispose()
    rt.cache.close()


def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", help="使用真实 Chrome 运行端到端测试")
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
