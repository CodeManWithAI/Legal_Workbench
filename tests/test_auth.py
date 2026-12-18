import json
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from caseaxis.protocol import COOKIE
from caseaxis.runtime import ROOT
from sqlalchemy import text

from tests.support import AUTH


def test_password(env):
    make, _, _ = env
    a = make()
    wrong = a.login(password="wrong")
    unknown = a.login(login_key="absent")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"] == unknown.json()["error"]
    assert a.session().status_code == 401
    assert a.login().status_code == 200
    assert a.session().status_code == 200
    assert a.client.post(AUTH + "verify").status_code == 404


def test_prelogin_consumed_once(env):
    make, _, _ = env
    a, b = make(), make()
    b.client.cookies.clear()
    b.client.cookies.set(COOKIE, a.client.cookies[COOKIE])
    b.headers = a.headers.copy()
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda c: c.login().status_code, [a, b])) == [200, 403]


def test_limit(env):
    make, now, db = env
    a = make()
    for _ in range(4):
        assert a.login(password="wrong").status_code == 401
    assert a.login(password="wrong").status_code == 429
    now[0] += 899
    assert a.login().status_code == 429
    now[0] += 1
    a.sign_in()
    with db.connect() as conn:
        assert conn.scalar(text("SELECT sum(failures) FROM credential")) == 0


def test_csrf_and_contract(env):
    make, _, _ = env
    a = make()
    old_id, old_csrf = a.client.cookies[COOKIE], a.headers
    assert (
        a.client.post(AUTH + "login", json=dict(login_key="lead", password=a.password)).status_code
        == 403
    )
    verified = a.login()
    assert old_id != a.client.cookies[COOKIE] and a.headers != old_csrf
    for flag in ["Secure", "HttpOnly", "SameSite=lax", "Path=/api/v1"]:
        assert flag in verified.headers["set-cookie"]
    assert a.client.post(AUTH + "logout", headers=old_csrf).status_code == 403
    session = a.session()
    assert session.json()["data"]["csrf_token"] == a.headers["X-CSRF-Token"]
    cases = json.loads((ROOT / "contracts/api/auth.json").read_text(encoding="utf8"))
    for key, res in [
        ("POST /auth/login", verified),
        ("GET /auth/session", session),
        ("POST /auth/logout", a.logout()),
    ]:
        assert res.status_code == 200 and UUID(res.json()["request_id"])
        assert set(res.json()["data"]) == set(cases[key]["response"]["data"])
        assert res.headers["cache-control"] == "no-store"
    assert a.session().status_code == 401
