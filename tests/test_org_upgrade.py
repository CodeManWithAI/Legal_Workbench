"""在有收件、文件版本和授权的隔离 V0.3 库上验证增量升级。"""

import hashlib

import pytest
from sqlalchemy import text

from database.migrate import migrate
from tests.test_intake_originals import row
from tests.test_org_library import search


@pytest.fixture(scope="module", autouse=True)
def intake_schema(space, request):
    if not request.config.getoption("--live"):
        pytest.skip("带原件的增量升级随 verify 运行")
    name, _ = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "base")
    migrate(name, "v6_originals")


def test_upgrade_with_files(space, kit, accounts):
    name, engine = space
    lead, assistant, _case, root, paths, _items = kit
    with engine.connect() as db:
        assert (
            db.scalar(text("SELECT version_num FROM alembic_version")) == "v6_originals"
        )
        tables = db.scalars(
            text("""
            SELECT tablename FROM pg_tables WHERE schemaname='public'
            AND tablename <> 'alembic_version' ORDER BY tablename
        """)
        ).all()
        assert db.scalar(text("SELECT count(*) FROM account")) == len(accounts) == 7
        assert db.scalar(text("SELECT count(*) FROM case_file")) >= 2
        assert db.scalar(text("SELECT count(*) FROM case_grant")) >= 1
        assert db.scalar(text("SELECT count(*) FROM file_version")) == len(paths) == 3

    def fingerprints():
        with engine.connect() as db:
            return {
                table: db.scalar(
                    text(f"""
                  SELECT md5(string_agg(doc, ',' ORDER BY doc))
                  FROM (SELECT to_jsonb(t)::text AS doc FROM "{table}" t) AS rows
                """)
                )
                for table in tables
            }

    before = fingerprints()
    migrate(name)
    migrate(name)
    assert fingerprints() == before
    with engine.connect() as db:
        assert (
            db.scalar(text("SELECT version_num FROM alembic_version")) == "v11_parsing"
        )
        assert db.scalar(text("SELECT count(*) FROM fact_version")) == 0
    assert search(lead, root)["total"] == 3
    assert search(lead, root, view="entries")["total"] == 0
    assert (
        assistant.client.post(
            root + "/search", headers=assistant.headers, json={}
        ).status_code
        == 403
    )
    for path in paths:
        item = row(lead, path)
        original = lead.client.get(
            path + "/original?file_version_id=" + item["file_version_id"]
        )
        assert original.status_code == 200
        assert hashlib.sha256(original.content).hexdigest() == item["sha256"]
