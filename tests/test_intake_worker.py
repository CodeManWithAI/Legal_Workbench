from caseaxis import inspection, worker
from sqlalchemy import text

from tests.test_intake_flow import FILES, group, info, manifest, prepared, submit


def test_lease(accounts, runtime, space, monkeypatch):
    b, a, c, _g = group(accounts)
    path, _ = prepared(a, c, manifest(b, FILES[:1]), FILES[:1])
    submit(a, path)
    one = worker.claim(runtime)
    assert one and not worker.claim(runtime)

    def expire():
        with space[1].begin() as db:
            db.execute(
                text("UPDATE outbox_event SET due_at=now() WHERE id=:id"),
                {"id": one.id},
            )

    expire()
    two = worker.claim(runtime)
    assert two.revision == one.revision + 1 and not worker.finish(
        runtime, one, inspection.PENDING
    )
    assert worker.finish(runtime, two, inspection.PENDING)
    expire()
    monkeypatch.setattr(inspection, "scan", lambda *a: inspection.PENDING)
    assert worker.process_one(runtime)
    for _ in range(2):
        item = info(b, path)["items"][0]
        assert item["state"] == "SECURITY_CHECK" and not item["file_version_id"]
    with space[1].connect() as db:
        assert (
            db.scalar(
                text("SELECT attempts FROM outbox_event WHERE id=:id"), {"id": one.id}
            )
            == 3
        )
