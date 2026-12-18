from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from caseaxis import auth
from caseaxis.protocol import COOKIE, Context
from redis.exceptions import ConnectionError
from sqlalchemy import text
from starlette.requests import Request

from database.seeds.control import change_password, revoke


def context(a, db):
    headers = [
        (b"cookie", (COOKIE + "=" + a.client.cookies[COOKIE]).encode()),
        (b"x-csrf-token", a.headers["X-CSRF-Token"].encode()),
        (b"x-caseaxis-activity", b"user"),
    ]
    return Context(a.rt, Request({"type": "http", "headers": headers}), db)


def test_timeout(env):
    make, now, admin = env
    a = make().sign_in()
    now[0] += 1799
    assert a.session().status_code == 200
    now[0] += 1
    assert a.session().status_code == 401
    b = make().sign_in()
    for _ in range(43):
        now[0] += 1000
        with admin.begin() as db:
            ctx = context(b, db)
            auth.session(ctx)
            auth.touch(ctx)
    now[0] += 199
    assert b.session().status_code == 200
    now[0] += 1
    assert b.session().status_code == 401


def test_devices(env):
    make, now, _ = env
    active = []
    for _ in range(3):
        active.append(make().sign_in())
        now[0] += 30
    a = make()
    assert a.login().status_code == 409
    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(lambda b: b.session().status_code, active)) == [200] * 3
    active[0].logout()
    now[0] += 30
    a.sign_in()
    assert a.session().status_code == 200


@pytest.mark.parametrize("action", ["disable", "forced", "membership"])
def test_revoke(env, action):
    make, now, admin = env
    a = make().sign_in()
    now[0] += 30
    b = make().sign_in()
    with admin.begin() as db:
        rid = revoke(db, "lead", action)
        assert (
            db.scalar(text("SELECT event FROM identity_audit WHERE request_id=:rid"), dict(rid=rid))
            == "revoke"
        )
    assert a.session().status_code == b.session().status_code == 401


def test_storage(env, monkeypatch):
    make, _, _ = env
    a = make().sign_in()
    with monkeypatch.context() as patch:

        def unavailable(*args):
            raise ConnectionError()

        patch.setattr(a.rt.cache, "get", unavailable)
        assert a.session().status_code == 503
    assert a.session().status_code == 200
    a.rt.cache.delete(a.rt.prefix + "session:" + a.client.cookies[COOKIE])
    assert a.session().status_code == 401


def test_audit(env, caplog):
    make, now, admin = env
    a = make()
    bad = a.login(login_key=uuid4().hex)
    success = a.login()
    values = [a.password, a.client.cookies[COOKIE], a.headers["X-CSRF-Token"]]
    out = a.logout()
    for _ in range(5):
        a.bootstrap()
        limited = a.login(password="wrong")
    for res, event in [(bad, "login"), (success, "login"), (out, "logout"), (limited, "limit")]:
        with admin.connect() as db:
            row = db.execute(
                text("SELECT * FROM identity_audit WHERE request_id=:id"),
                dict(id=res.json()["request_id"]),
            ).one()
        assert row.event == event
        assert all(
            v not in caplog.text and v not in str((row.reason, row.result, row.event))
            for v in values
        )


def test_password_rotation(env, users):
    make, now, admin = env
    a = make().sign_in()
    now[0] += 30
    b = make().sign_in()
    now[0] += 30
    with admin.begin() as db:
        ctx = context(a, db)
        replacement = uuid4().hex
        change_password(ctx, a.password, replacement)
    assert a.session().status_code == b.session().status_code == 401
    a.client.cookies.clear()
    a.client.cookies.set(COOKIE, ctx.cookie[0])
    assert a.session().status_code == 200
    assert make().login().status_code == 401
    users["lead"] = replacement
    assert make().login().status_code == 200


def test_device_race(env):
    make, _, _ = env
    clients = [make() for _ in range(4)]
    with ThreadPoolExecutor(4) as pool:
        statuses = list(pool.map(lambda c: c.login().status_code, clients))
    assert sorted(statuses) == [200, 200, 200, 409]
