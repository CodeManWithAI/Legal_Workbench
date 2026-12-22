"""空库、停用和重复迁移，不接触日常库。"""

from caseaxis.retrieval_scope import enabled
from sqlalchemy import text

from database.migrate import migrate


def test_fresh(space):
    name, db = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "base")
    for _ in range(2):
        migrate(name, "v13_retrieval")
        with db.connect() as conn:
            assert enabled(conn)
            assert not conn.scalar(text("SELECT count(*) FROM retrieval_job"))
            assert not conn.scalar(text("SELECT count(*) FROM retrieval_pack"))
    migrate(name, "base")
    migrate(name)
    with db.connect() as conn:
        assert not enabled(conn)
