"""隔离数据库中的实际并发、回执和版本测试。"""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from caseaxis import ai
from caseaxis import ai_billing as b
from caseaxis.protocol import Problem
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


def create(db):
    def insert(sql, **args):
        return db.scalar(text("INSERT INTO " + sql + " RETURNING id"), args)

    name = uuid4().hex
    firm = insert("firm(name) VALUES (:n)", n=name)
    uid = insert("account(login_key,display_name) VALUES (:n,'合成主办')", n=name)
    mid = insert(
        "firm_member(firm_id,account_id,role,can_lead) VALUES(:f,:u,'主办律师',true)",
        f=firm,
        u=uid,
    )
    cid = insert(
        """case_file(firm_id,case_no,title,case_type,stage,status,lead_id)
              VALUES(:f,'A-1','隔离样本','民事','一审','办理中',:m)""",
        f=firm,
        m=mid,
    )
    member = insert(
        """case_member(firm_id,case_id,membership_id,is_lead,case_role)
              VALUES(:f,:c,:m,true,'lead')""",
        f=firm,
        c=cid,
        m=mid,
    )
    return {"firm": firm, "uid": uid, "mid": mid}, cid, member


@pytest.fixture
def tenant(space, monkeypatch):
    monkeypatch.setenv("CASEAXIS_AI_FIXTURES", "1")
    with space[1].begin() as db:
        return create(db)


def start(db, tenant, sample="single", key=None):
    return ai.submit(db, *tenant[:2], sample, 1, key or uuid4(), uuid4())["run_id"]


def test_isolation(space, runtime, tenant, monkeypatch):
    assert space[0].startswith("caseaxis_test_") and space[0] in runtime.prefix
    with space[1].begin() as db:
        other = create(db)
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(
                text("""INSERT INTO ai_run(firm_id,case_id,actor_id,member_id,sample,
                       input_version,state,total) VALUES(:firm,:c,:mid,:m,'single',1,'QUEUED',1)"""),
                dict(tenant[0], c=tenant[1], m=other[2]),
            )
    with runtime.db.begin() as db:
        with pytest.raises(Problem):
            start(db, (other[0], tenant[1]))
        for invalid in ("https://example.invalid", "a.pdf", {"member": "fake"}):
            with pytest.raises(Problem):
                start(db, tenant, invalid)
        run = start(db, tenant)
        assert not ai.usage(db, other[0]["firm"], tenant[1], tenant[2])["entries"]
        assert not db.scalar(text("select count(*) from outbox_event"))
        monkeypatch.delenv("CASEAXIS_AI_FIXTURES")
        with pytest.raises(Problem):
            start(db, tenant)
        assert ai.run_row(db, run).total == 1


def test_atomic(space, runtime, tenant, monkeypatch):
    key = uuid4()

    def send(_):
        with runtime.db.begin() as db:
            return start(db, tenant, key=key)

    with ThreadPoolExecutor(2) as ex:
        assert len(set(ex.map(send, range(2)))) == 1
    with runtime.db.begin() as db:
        with pytest.raises(Problem, match=".*") as error:
            start(db, tenant, "six", key)
        assert error.value.code == "KEY_CONFLICT"
        for module, name in [
            (b, "reserve"),
            (ai, "enqueue"),
            (ai, "change"),
            (ai, "audit"),
        ]:
            original = getattr(module, name)

            def fail(*args, original=original, **kwargs):
                original(*args, **kwargs)
                raise RuntimeError()

            with monkeypatch.context() as m:
                m.setattr(module, name, fail)
                with pytest.raises(RuntimeError):
                    start(db, tenant)
        assert (
            db.scalar(
                text("SELECT count(*) FROM ai_run WHERE case_id=:c"), {"c": tenant[1]}
            )
            == 1
        )
        assert ai.usage(db, tenant[0]["firm"], *tenant[1:])["reserved"] == "1.000000"


def test_parallel(space, runtime, tenant):
    with runtime.db.begin() as db:
        ids = [start(db, tenant, "blocked") for _ in range(2)]
    with space[1].begin() as db:
        db.execute(
            text("""UPDATE budget_account SET ceiling=CASE level WHEN 'firm' THEN 10
                      WHEN 'case' THEN 6 ELSE 5 END WHERE firm_id=:firm"""),
            tenant[0],
        )

    def allocate(run_id):
        with runtime.db.begin() as db:
            return b.reserve(db, ai.run_row(db, run_id), 4)

    with ThreadPoolExecutor(2) as ex:
        assert sum(ex.map(allocate, ids)) == 1
    with runtime.db.begin() as db:
        assert ai.usage(db, tenant[0]["firm"], *tenant[1:])["reserved"] == "4.000000"


def test_reconcile(runtime, tenant):
    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, tenant))
        b.reserve(db, run, 3)
        b.adjust(db, run, "first", "settle", 1)
        b.adjust(db, run, "unknown", "pending", 2)
        ai.stop(db, run, "CANCELLED", "CANCELLED")

        def summary():
            return ai.usage(db, tenant[0]["firm"], *tenant[1:])

        assert summary()["pending"] == summary()["reserved"] == "2.000000"
        b.adjust(db, run, "late", "confirm", 1)
        assert not b.adjust(db, run, "late", "confirm", 1)
        b.adjust(db, run, "free", "clear", 1)
        assert summary()["settled"] == "2.000000"
        assert summary()["reserved"] == "0.000000"
        first = db.scalar(
            text("SELECT id FROM usage_entry WHERE run_id=:r AND entry_key='first'"),
            {"r": run.id},
        )
        b.reverse(db, run, first)
        b.reverse(db, run, first)
        assert summary()["settled"] == "1.000000"


def test_limits(space, runtime, tenant):
    from types import SimpleNamespace

    for pct in (50, 80, 90, 100):
        assert (
            b.warning(SimpleNamespace(ceiling=100, reserved=25, settled=pct - 25))
            == pct
        )
    assert b.warning(SimpleNamespace(ceiling=0)) == 100
    assert (
        str(
            b.estimate(
                {"cached": 1, "tokens": 3},
                {"tokens": "0.0000001", "cached": "0.0000002"},
            )
        )
        == "0.000001"
    )
    with pytest.raises(ValueError):
        b.estimate({"unknown": 1}, {})
    with runtime.db.begin() as db:
        run = ai.run_row(db, start(db, tenant, "blocked"))
        with pytest.raises(Problem):
            ai.control(
                db, *tenant[:2], run.id, "resume", run.revision, uuid4(), uuid4()
            )
    with space[1].begin() as db:
        db.execute(
            text("UPDATE budget_account SET ceiling=4,protected=2 WHERE run_id=:r"),
            {"r": run.id},
        )
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(
                text("""INSERT INTO budget_account(level,period_key,firm_id,ceiling)
                     SELECT level,period_key,firm_id,ceiling FROM budget_account WHERE level='firm' LIMIT 1""")
            )
    with runtime.db.begin() as db:
        assert not b.reserve(db, run, 3, mandatory=False)
        assert not b.reserve(db, run, 5)
        result = ai.control(
            db, *tenant[:2], run.id, "resume", run.revision, uuid4(), uuid4()
        )
        assert result["state"] == "QUEUED"
