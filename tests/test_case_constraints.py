import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from database.seeds.demo import seed
from tests.test_cases import extra


def test_case_constraints(space, runtime):
    _, admin = space
    seed(admin)
    with admin.begin() as db:
        a = db.execute(text("SELECT * FROM case_member WHERE is_lead")).one()
        foreign = extra(db)
        other = db.scalar(text("SELECT id FROM case_member WHERE case_id=:x"), {"x": foreign})
        who = db.scalar(
            text("""INSERT INTO case_member(firm_id,case_id,membership_id,case_role)
            SELECT firm_id,:c,id,'assistant' FROM firm_member WHERE role='律师助理' RETURNING id"""),
            {"c": a.case_id},
        )
    with runtime.db.begin() as db:
        query = text("""INSERT INTO case_grant(firm_id,case_id,grantor_id,grantee_id,action,scope_kind,valid_from,valid_until,state)
             VALUES(:f,:c,:grantor,:who,'upload','case',now(),now()+:period * interval '1 day','active')""")
        params = {"f": a.firm_id, "c": a.case_id, "grantor": a.id, "who": who, "period": 1}
        for bad in ({"who": other}, {"period": 0}):
            with pytest.raises(IntegrityError), db.begin_nested():
                db.execute(query, params | bad)
        db.execute(query, params)
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(query, params)
        for stmt in (
            "DELETE FROM case_audit",
            "UPDATE case_audit SET action='x'",
            "DELETE FROM case_file",
        ):
            with pytest.raises(ProgrammingError), db.begin_nested():
                db.execute(text(stmt))
