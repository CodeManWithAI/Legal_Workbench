from uuid import uuid4

from sqlalchemy import text

from database.seeds.demo import PEOPLE, enroll, seed


def test_initialize(space, runtime, capsys):
    _, admin = space
    seed(admin)
    secrets = []

    def prompt(key):
        password = uuid4().hex
        secrets.append(password)
        return password

    def snapshot():
        with admin.connect() as conn:
            return conn.execute(
                text("""SELECT a.login_key, a.id, f.id, c.id, m.id,
                p.secret_enc,p.password_hash,p.enabled FROM account a JOIN firm_member f ON f.account_id=a.id
                JOIN credential p ON p.account_id=a.id LEFT JOIN case_member m ON m.membership_id=f.id
                LEFT JOIN case_file c ON c.id=m.case_id ORDER BY a.login_key""")
            ).all()

    for key in PEOPLE:
        assert enroll(admin, key, prompt)
    before = snapshot()
    assert len(before) == len(PEOPLE) and all(r[-1] and r[5] is None for r in before)
    assert [r[0] for r in before if r[3]] == ["lead"]
    seed(admin)
    for key in PEOPLE:
        assert not enroll(admin, key, prompt)
    assert before == snapshot() and len(secrets) == len(PEOPLE)
    with admin.begin() as conn:
        conn.execute(text("UPDATE case_member SET active=false"))
    seed(admin)
    with admin.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM case_member WHERE active")) == 0
    output = str(capsys.readouterr()) + str(before)
    assert not any(value in output for value in secrets)


def test_no_empty_password(space):
    import pytest

    seed(space[1])
    with space[1].begin() as db:
        db.execute(
            text(
                "DELETE FROM credential WHERE account_id=(SELECT id FROM account WHERE login_key='assistant')"
            )
        )
    for invalid in ["", "123", " " * 14]:
        with pytest.raises(ValueError):
            enroll(space[1], "assistant", lambda key: invalid)
