from uuid import uuid4

from database.seeds.demo import PEOPLE, enroll, seed


def test_each_demo_role_has_its_own_login(space, runtime):
    from tests.support import CASES, Browser

    _, admin = space
    seed(admin)
    expected = {
        "lead": "主办律师",
        "counsel": "协办律师",
        "assistant": "律师助理",
        "admin": "律所管理员",
        "ops": "系统运维",
        "successor": "接任律师",
        "observer": "律师",
    }
    assert set(PEOPLE) == set(expected)
    users = {key: uuid4().hex for key in expected}
    for key, role in expected.items():
        assert enroll(admin, key, users.__getitem__)
        browser = Browser(runtime, users, key).sign_in()
        assert browser.session().json()["data"]["role"] == role
        assert browser.client.get(CASES).json()["data"]["total"] == (1 if key == "lead" else 0)
        assert browser.logout().status_code == 200
