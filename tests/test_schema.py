from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database.migrate import migrate


def test_scope(space):
    _name, engine = space
    with engine.begin() as db:

        def create(query, **values):
            return db.scalar(text("INSERT INTO " + query + " RETURNING id"), values)

        def member(firm):
            uid = create("account(login_key,display_name) VALUES (:k,'测试')", k=uuid4().hex)
            return create(
                "firm_member(firm_id,account_id,role,can_lead) VALUES (:f,:a,'律师',true)",
                f=firm,
                a=uid,
            )

        firm = create("firm(name) VALUES ('甲')")
        lead, peer = member(firm), member(firm)
        other = member(create("firm(name) VALUES ('乙')"))
        insert = """case_file(firm_id,case_no,title,case_type,stage,status,lead_id)
                    VALUES (:f,'001','合成案件','民事','一审','办理中',:m)"""
        grant = "case_member(firm_id,case_id,membership_id,is_lead,case_role) VALUES (:f,:c,:m,true,'lead')"
        case = create(insert, f=firm, m=lead)
        create(grant, f=firm, c=case, m=lead)
        for sql, key in [
            (insert, lead),
            (grant.replace("true,'lead'", "false,'counsel'"), other),
            (grant, peer),
        ]:
            with pytest.raises(IntegrityError), db.begin_nested():
                create(sql, f=firm, m=key, c=case)


def test_migration(space, runtime):
    from caseaxis.credentials import hasher
    from sqlalchemy.exc import ProgrammingError

    name, engine = space
    migrate(name, "base")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('credential')")) is None
    migrate(name, "v2_auth")
    with engine.begin() as conn:
        uid = conn.scalar(
            text("INSERT INTO account(login_key,display_name) VALUES ('local','测试') RETURNING id")
        )
        password, key = uuid4().hex, uuid4().bytes
        conn.execute(
            text(
                "INSERT INTO credential(account_id,password_hash,secret_enc,bound) VALUES (:id,:p,:s,true)"
            ),
            {"id": uid, "p": hasher.hash(password), "s": runtime.cipher.encrypt(key)},
        )
    migrate(name)
    with runtime.db.begin() as conn:
        row = conn.execute(text("SELECT * FROM credential")).one()
        assert row.enabled and hasher.verify(row.password_hash, password)
        assert row.password_hash.startswith("$argon2id$") and password not in row.password_hash
        assert runtime.cipher.decrypt(row.secret_enc) == key and key != row.secret_enc
        req = uuid4()
        conn.execute(
            text(
                "INSERT INTO identity_audit(request_id,event,result,reason) VALUES (:id,'login','deny','invalid')"
            ),
            {"id": req},
        )
        assert conn.scalar(text("SELECT request_id FROM identity_audit")) == req
        with pytest.raises(ProgrammingError), conn.begin_nested():
            conn.execute(text("DELETE FROM identity_audit"))
