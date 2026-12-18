from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from database.seeds.demo import seed
from tests.test_cases import extra


def test_links(space, runtime):
    seed(space[1])
    with space[1].begin() as c:
        ext = extra(c, True)
        firm, case, owner = c.execute(
            text("SELECT firm_id,case_id,id FROM case_member WHERE case_id<>:c"),
            {"c": ext},
        ).one()
    with runtime.db.begin() as c:
        q = text("""INSERT INTO intake_submission(firm_id,case_id,uploader_id,uploader_role,request_key,request_digest,total_bytes,submission_no,expires_at)
            VALUES(:f,:c,:m,'lead',:k,'test',1,'A',now()) RETURNING id""")
        args = {"f": firm, "c": case, "m": owner, "k": uuid4()}
        c.execute(q, args)
        for changes in [{"k": uuid4()}, {"c": ext}]:
            with pytest.raises(IntegrityError), c.begin_nested():
                c.execute(q, args | changes)
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM pg_indexes WHERE indexname IN ('live_part','one_session')"
                )
            )
            == 2
        )
        with pytest.raises(IntegrityError), c.begin_nested():
            c.execute(
                text("""INSERT INTO upload_part(firm_id,case_id,item_id,session_id,part_no,size_bytes,checksum,object_key,expires_at)
            VALUES(:f,:c,:m,:m,0,1,'x','x',now())"""),
                args,
            )


def test_immutable(runtime):
    with runtime.db.begin() as c:
        for stmt in [
            "UPDATE file_version SET sha256='x'",
            "DELETE FROM object_asset",
            "DELETE FROM item_review",
            "DELETE FROM case_audit",
        ]:
            with pytest.raises(ProgrammingError), c.begin_nested():
                c.execute(text(stmt))
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE conrelid='outbox_event'::regclass AND contype='u'"
                )
            )
            >= 2
        )
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE conrelid='file_version'::regclass AND contype='u'"
                )
            )
            >= 3
        )


def test_v4_upgrade(space, runtime):
    from alembic import command
    from alembic.config import Config
    from caseaxis.runtime import ROOT

    from database.migrate import migrate
    from database.seeds.demo import PEOPLE, enroll
    from tests.support import Browser

    name, engine = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "base")
    migrate(name, "v4_case_management")
    seed(engine)
    users = {k: uuid4().hex for k in PEOPLE}
    for key in PEOPLE:
        assert enroll(engine, key, users.__getitem__)

    # 构造旧版本真实数据，无需调用新版授权查询。
    def add_legacy(db, c):
        return db.scalar(
            text("""INSERT INTO case_grant(firm_id,case_id,grantor_id,grantee_id,action,scope_kind,valid_from,valid_until,state)
         SELECT m.firm_id,m.case_id,m.id,g.id,'upload','case',now(),now()+interval '1 day','active'
         FROM case_member m JOIN case_member g ON m.case_id=g.case_id
         WHERE m.is_lead AND NOT g.is_lead AND m.case_id=:cid RETURNING id"""),
            {"cid": c.split("/")[-1]},
        )

    with engine.begin() as db:
        for _ in range(2):
            cid = db.scalar(
                text("""INSERT INTO case_file(firm_id,case_no,title,case_type,stage,status,lead_id)
              SELECT firm_id,:no,'旧案','合同纠纷','一审','办理中',lead_id FROM case_file WHERE case_no='YH-2026-001' RETURNING id"""),
                {"no": uuid4().hex},
            )
            db.execute(
                text("""INSERT INTO case_member(firm_id,case_id,membership_id,case_role,is_lead)
              SELECT m.firm_id,:id,m.id,a.login_key,a.login_key='lead' FROM firm_member m JOIN account a ON a.id=m.account_id
              WHERE a.login_key IN ('lead','assistant')"""),
                {"id": cid},
            )
            add_legacy(db, "/" + str(cid))
        ev = db.scalar(
            text("""INSERT INTO case_audit(firm_id,case_id,actor_account_id,actor_member_id,actor_role,action,object_kind,request_id,outcome)
         SELECT c.firm_id,c.id,m.account_id,m.id,'lead','handover','case',gen_random_uuid(),'ok' FROM case_file c JOIN firm_member m ON m.id=c.lead_id WHERE c.id=:id RETURNING id"""),
            {"id": cid},
        )
        db.execute(
            text(
                "UPDATE case_grant SET state='paused',paused_by=:ev WHERE case_id=:id"
            ),
            {"id": cid, "ev": ev},
        )

    def snapshot():
        with engine.connect() as conn:
            return [
                conn.execute(text(query)).all()
                for query in [
                    "SELECT id,active FROM account ORDER BY id",
                    "SELECT id,lead_id FROM case_file ORDER BY id",
                    "SELECT id,state,valid_until FROM case_grant ORDER BY id",
                    "SELECT id FROM case_audit ORDER BY id",
                ]
            ]

    old = snapshot()
    migrate(name)
    migrate(name)
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "database/migrations"))
    with engine.begin() as c:
        cfg.attributes["connection"] = c
        command.downgrade(cfg, "v4_case_management")
    assert snapshot() == old
    migrate(name)
    assert snapshot() == old
    for k in PEOPLE:
        assert Browser(runtime, users, k).sign_in().logout().status_code == 200
