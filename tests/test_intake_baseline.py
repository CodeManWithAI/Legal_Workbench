from sqlalchemy import text

from scripts.diagnose import BUCKET, checksum, storage, write_object
from tests.test_case_commands import data, info, new
from tests.test_case_team import add, allow, post
from tests.test_cases import extra


def test_isolation(accounts, space, runtime):
    name, admin = space
    assert (
        name.startswith("caseaxis_test_") and runtime.prefix == "caseaxis:" + name + ":"
    )
    assert runtime.db.url.database == name
    assert len(accounts) == 7
    b, a, n = (accounts[k] for k in ("lead", "assistant", "successor"))
    first = new(b)
    allow(b, first, add(b, first, "assistant", a))
    post(
        b,
        first + "/handover",
        {"new_lead_id": data(n.session())["membership_id"], "reason": "交接测试"},
        3,
        "handover",
    )
    second = new(b)
    allow(b, second, add(b, second, "assistant", a))
    with admin.begin() as db:
        ext = extra(db, True)
        assert db.scalar(text("SELECT count(*) FROM case_audit")) >= 7
    assert b.client.get("/api/v1/cases/" + ext).status_code == 404
    assert info(n, first + "/grants")["items"][0]["state"] == "paused"
    assert info(a, second + "/grants")["items"][0]["state"] == "active"
    client = storage()
    key = "checks/" + name + "/baseline"
    try:
        assert write_object(client, key) == checksum(client, key)
    finally:
        client.remove_object(BUCKET, key)
