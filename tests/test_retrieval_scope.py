"""在独立库用真实合成原件验证两层权限。"""

from types import SimpleNamespace

import pytest
from caseaxis.protocol import Problem
from caseaxis.retrieval_scope import scope
from sqlalchemy import text

from database.migrate import migrate
from tests.test_intake_flow import info
from tests.test_org_library import make_unit, review


def test_layers(kit, space):
    name, db = space
    lead, _, case, root, _, items = kit
    cid = case.split("/")[-1]
    first, second = items[:2]
    one = make_unit(lead, root, first, quote="收到45万元")
    review(lead, root, first, one)
    migrate(name, "v13_retrieval")
    two = make_unit(lead, root, first, quote="余款未交")
    third = make_unit(lead, root, second, quote="另笔借款")
    review(lead, root, second, third)
    with db.begin() as conn:
        firm = conn.scalar(
            text("SELECT firm_id FROM case_file WHERE id=:c"), {"c": cid}
        )

        def query(sql, **kw):
            return conn.execute(text(sql), dict(cid=cid, firm=firm, **kw))

        op = SimpleNamespace(db=conn, query=query, rights={first: ["read_original"]})
        assert list(scope(op, False)) == [one]
        with pytest.raises(Problem):
            scope(op, True)
        op.rights[first].append("edit_split")
        assert list(scope(op, True)) == [two]
        for change in ("source_check=NULL", "blocked_at=now()", "state='ISOLATED'"):
            trial = conn.begin_nested()
            query(f"UPDATE intake_item SET {change} WHERE id=:doc", doc=first)
            assert not scope(op, False) and not scope(op, True)
            trial.rollback()
        assert (
            query("SELECT count(*) FROM retrieval_job WHERE case_id=:cid").scalar() == 2
        )
        op.query = lambda sql, **kw: conn.execute(
            text(sql), dict(cid="00000000-0000-0000-0000-000000000000", firm=firm, **kw)
        )
        assert not scope(op, False)
    review(lead, root, first, two, "退回")
    assert info(lead, root + "/items/" + first)["file_version_id"]
    with db.connect() as conn:
        op.db = conn
        op.query = query
        assert not scope(op, True)
        assert list(scope(op, False)) == [one]
