from uuid import uuid4

from caseaxis.main import create_app
from caseaxis.protocol import PREFIX
from fastapi.testclient import TestClient
from sqlalchemy import text

from database.seeds.demo import enroll, seed

AUTH = PREFIX + "/auth/"
CASES = PREFIX + "/cases"


def prepare(rt, admin):
    seed(admin)
    users = {}

    for key in ("lead", "observer"):
        users[key] = uuid4().hex
        assert enroll(admin, key, lambda k: users[k])
    return users


class Browser:
    def __init__(self, rt, users, key="lead"):
        self.rt, self.key = rt, key
        self.password = users[key]
        self.client = TestClient(create_app(rt), base_url="https://127.0.0.1")
        self.bootstrap()

    def bootstrap(self):
        res = self.client.get(AUTH + "bootstrap")
        assert res.status_code == 200, res.text
        self.headers = {"X-CSRF-Token": res.json()["data"]["csrf_token"]}

    def login(self, **kwargs):
        body = dict(login_key=self.key, password=self.password)
        body.update(kwargs)
        res = self.client.post(AUTH + "login", json=body, headers=self.headers)
        if res.status_code == 200:
            self.headers = {"X-CSRF-Token": res.json()["data"]["csrf_token"]}
        return res

    def sign_in(self):
        res = self.login()
        assert res.status_code == 200, res.text
        return self

    def session(self):
        return self.client.get(AUTH + "session")

    def logout(self):
        return self.client.post(AUTH + "logout", headers=self.headers)


def reset(admin):
    with admin.begin() as db:
        db.execute(text("UPDATE account SET active=true, session_epoch=session_epoch+1"))
        db.execute(text("UPDATE firm_member SET active=true"))
        db.execute(text("UPDATE credential SET failures=0,locked_until=NULL"))
