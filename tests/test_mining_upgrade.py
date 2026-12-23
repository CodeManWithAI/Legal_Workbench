"""新分支升级前后校验合成原件、业务数据、归属和日常/演练隔离。"""

from contextlib import contextmanager
from hashlib import sha256

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from database.migrate import migrate
from tests.conftest import isolated_space
from tests.test_case_commands import info, new
from tests.test_intake_originals import row
from tests.test_org_library import make_unit, review


def test_v15_cannot_mix_mining():
    with contextmanager(isolated_space)() as (name, admin):
        migrate(name, "v15_agents")
        with pytest.raises(DBAPIError, match="演练库不能启用真实挖掘"):
            migrate(name, "v16_mining")
        with admin.connect() as db:
            assert (
                db.scalar(text("SELECT version_num FROM alembic_version"))
                == "v15_agents"
            )
            assert db.scalar(text("SELECT to_regclass('public.mining_run')")) is None


def test_upgrade_from_v14(kit, space):
    lead, _, case, root, paths, items = kit
    name, admin = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "v14_legal")
    uid = make_unit(lead, root, items[0], quote="张某出具借条32万元。")
    review(lead, root, items[0], uid)
    other = new(lead)
    assert lead.client.get(root + "/mining").status_code in (404, 503)

    def originals():
        for path in paths:
            version = row(lead, path)["file_version_id"]
            response = lead.client.get(path + "/original?file_version_id=" + version)
            assert response.status_code == 200 and response.content
            yield version, sha256(response.content).hexdigest()

    def snapshot(conn, tables):
        return {
            table: conn.scalar(
                text(f"""SELECT md5(string_agg(md5(to_jsonb(x)::text),''
                ORDER BY md5(to_jsonb(x)::text))) FROM "{table}" x""")
            )
            for table in tables
        }

    before_files = list(originals())
    with admin.begin() as db:
        tables = db.scalars(
            text("""SELECT tablename FROM pg_tables
            WHERE schemaname='public' AND tablename!='alembic_version'""")
        ).all()
        before = snapshot(db, tables)
    migrate(name, "v16_mining")
    migrate(name, "v16_mining")
    with pytest.raises(DBAPIError, match="挖掘库不能安装演练结构"):
        migrate(name, "v15_agents")
    migrate(name)
    with admin.begin() as db:
        assert snapshot(db, tables) == before
        assert (
            db.scalar(text("SELECT version_num FROM alembic_version")) == "v16_mining"
        )
        assert db.scalar(text("SELECT to_regclass('public.agent_flow')")) is None
        for table in ("mining_run", "mining_branch", "mining_review"):
            assert not db.scalar(text(f"SELECT count(*) FROM {table}"))
        # 同所、同一主办的另案成员也不能写成本案运行的所有人。
        wrong = db.scalar(
            text("SELECT id FROM case_member WHERE case_id=:other AND active"),
            {"other": other.split("/")[-1]},
        )
        assert wrong
        with pytest.raises(IntegrityError) as exc, db.begin_nested():
            db.execute(
                text("""INSERT INTO mining_run(firm_id,case_id,owner_id,version,
                question,mode,omitted,source_ids)
                SELECT firm_id,id,:wrong,'v','核对付款','rules',0,'[]'
                FROM case_file WHERE id=:cid"""),
                {"cid": case.split("/")[-1], "wrong": wrong},
            )
        assert exc.value.orig.sqlstate == "23503"
    assert list(originals()) == before_files
    assert info(lead, root + "/mining")["plan"]["eligible"] == 1
    assert (
        info(lead, root + "/retrieval/source/" + uid)["quote"] == "张某出具借条32万元。"
    )
