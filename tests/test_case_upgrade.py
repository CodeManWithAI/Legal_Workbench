"""在隔离数据库保留真实的 v3 升级路径。"""

from uuid import uuid4

import pytest
from sqlalchemy import text

from database.migrate import migrate
from database.seeds.demo import PEOPLE, enroll, seed
from tests.support import Browser


def snapshot(engine):
    with engine.connect() as db:
        return tuple(
            db.execute(text(sql)).all()
            for sql in (
                "SELECT id, login_key, active FROM account ORDER BY id",
                "SELECT id, case_no, case_type, lead_id FROM case_file ORDER BY id",
                "SELECT id, membership_id, is_lead, active FROM case_member ORDER BY id",
                "SELECT id FROM identity_audit ORDER BY id",
            )
        )


@pytest.fixture(scope="module")
def legacy(space):
    name, admin = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "base")
    migrate(name, "v3_password")
    seed(admin)
    users = {key: uuid4().hex for key in PEOPLE}
    for key in users:
        assert enroll(admin, key, users.__getitem__)
    with admin.begin() as db:
        db.execute(
            text("""INSERT INTO case_member (firm_id,case_id,membership_id,active)
          SELECT c.firm_id,c.id,m.id,false FROM case_file c
          JOIN firm_member m ON m.firm_id=c.firm_id
          JOIN account a ON a.id=m.account_id WHERE a.login_key='assistant'""")
        )
    before = snapshot(admin)
    assert tuple(map(len, before)) == (7, 1, 2, 7)
    assert before[1][0][1:3] == ("YH-2026-001", "民事诉讼")
    assert sum(row.active for row in before[2]) == 1
    return users, before


def test_upgrade_baseline(legacy):
    assert set(legacy[0]) == set(PEOPLE)


def test_preserved(legacy, space, runtime):
    users, before = legacy
    name, admin = space
    migrate(name)
    seed(admin)
    assert all(not enroll(admin, k, users.__getitem__) for k in users)
    assert snapshot(admin) == before
    with admin.connect() as db:
        assert (
            db.scalar(text("SELECT case_role FROM case_member WHERE NOT active"))
            == "assistant"
        )
        assert (
            db.scalar(
                text("SELECT count(*) FROM case_file WHERE updated_at=created_at")
            )
            == 1
        )
    for key in users:
        assert Browser(runtime, users, key).sign_in().logout().status_code == 200


def test_empty_roundtrip(legacy, space):
    from alembic import command
    from alembic.config import Config
    from caseaxis.runtime import ROOT

    name, engine = space
    assert name.startswith("caseaxis_test_")
    migrate(name)
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "database/migrations"))
    with engine.begin() as db:
        assert db.scalar(text("SELECT count(*) FROM case_audit")) == 0
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "v3_password")
        assert db.scalar(text("SELECT to_regclass('case_grant')")) is None
    migrate(name)
    with engine.connect() as db:
        assert (
            db.scalar(text("SELECT version_num FROM alembic_version")) == "v11_parsing"
        )
