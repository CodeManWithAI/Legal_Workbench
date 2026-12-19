import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_case_commands import new


def test_scope_and_positions(space, accounts):
    c, d = [new(accounts["lead"]).split("/")[-1] for _ in range(2)]
    with space[1].begin() as db:

        def entity(case):
            return db.execute(
                text(
                    "SELECT firm_id,case_id,id FROM case_member WHERE case_id=:c and is_lead"
                ),
                {"c": case},
            ).one()

        base = entity(c)

        def insert(member):
            return db.scalar(
                text("""INSERT INTO review_revision(firm_id,case_id,author_id,
               state,kind,chain_id,payload,items,deps) VALUES(:f,:c,:a,'draft','draft',gen_random_uuid(),
               '{}'::jsonb,ARRAY[gen_random_uuid()],'{}') RETURNING id"""),
                {"f": base.firm_id, "c": c, "a": member},
            )

        with pytest.raises(IntegrityError), db.begin_nested():
            insert(entity(d).id)
        draft = insert(base.id)

        def entry():
            db.execute(
                text(
                    "INSERT INTO evidence(firm_id,case_id,draft_id,position) VALUES(:f,:c,:t,1)"
                ),
                {"f": base.firm_id, "c": c, "t": draft},
            )

        entry()
        with pytest.raises(IntegrityError), db.begin_nested():
            entry()
        assert not db.scalar(
            text(
                "SELECT has_table_privilege('caseaxis_app','review_revision','UPDATE')"
            )
        )


def test_fact_schema(space, accounts):
    case = new(accounts["lead"]).split("/")[-1]
    with space[1].begin() as db:
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        member, firm = db.execute(
            text("SELECT id,firm_id FROM case_member WHERE case_id=:c AND is_lead"),
            {"c": case},
        ).one()
        address = {"c": case, "f": firm, "m": member}

        def insert(table, cols="", args="", **kw):
            return db.scalar(
                text(f"""INSERT INTO {table}(case_id,firm_id,author_id,chain_id,state,items,deps,payload{cols})
                VALUES(:c,:f,:m,gen_random_uuid(),'候选',ARRAY[gen_random_uuid()],'{{}}','{{}}'{args})
                RETURNING id"""),
                address | kw,
            )

        p = insert("proposition")
        v = insert("fact_version", ",prop_id,amount,active", ",:p,500000.12,true", p=p)
        assert (
            str(
                db.scalar(
                    text("SELECT amount FROM fact_version WHERE id=:id"), {"id": v}
                )
            )
            == "500000.12"
        )
        with pytest.raises(IntegrityError), db.begin_nested():
            insert("fact_version", ",prop_id,active", ",:p,true", p=p)
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(
                text(
                    "INSERT INTO case_event(case_id,firm_id,from_at,to_at) VALUES(:c,:f,now(),now()-interval '1 day')"
                ),
                address,
            )
        with pytest.raises(IntegrityError), db.begin_nested():
            insert("origin_group_version", ",prop_id,dimension", ",:p,'OTHER'", p=p)
        assert not db.scalar(
            text(
                "SELECT has_column_privilege('caseaxis_app','fact_version','payload','UPDATE')"
            )
        )
