"""EW-E 领取、审计、中断重放、越权、并发、跨文件。全程隔离库。"""

from concurrent.futures import ThreadPoolExecutor

from caseaxis import parse_jobs
from caseaxis.operations import Operation
from sqlalchemy import text

from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import add, post
from tests.test_org_access import grant
from tests.test_parsing import receive, start


def test_atomic_claims(accounts, runtime, monkeypatch):
    lead, helper, root, body, items = receive(
        accounts,
        runtime,
        monkeypatch,
        [
            ("编排.txt", "原文摘要。\n记录完毕。".encode()),
            ("其他.txt", "外部材料。".encode()),
        ],
    )
    case = root.removesuffix("/parsing")
    member = info(lead, items[0].split("/items/")[0])["uploader_id"]
    grant(lead, case, member, "read_original")
    grant(lead, case, member, "edit_split")
    counsel = accounts["counsel"]
    attorney = add(lead, case, "counsel", counsel)
    grant(lead, case, attorney, "read_original")
    verify = grant(lead, case, attorney, "verify_material")
    runs = start(lead, root, body)["runs"]
    assert parse_jobs.process_one(runtime) and parse_jobs.process_one(runtime)
    results = sorted(
        (info(lead, root + "/runs/" + r["id"]) for r in runs),
        key=lambda r: len(r["units"]),
    )
    second, r = results
    path = case + "/organization/items/" + r["item_id"] + "/batch-reviews"

    def pack(data):
        return {
            "file_version_id": data["file_version_id"],
            "source_revision": data["source_revision"],
            "run_id": data["id"],
            "reason": "审阅合成片段",
            "selected": [
                {"id": u["id"], "revision": u["review"]["revision"]}
                for u in data["units"]
            ],
        }

    h = headers(counsel, r["item_revision"])
    reg = pack(r)

    def send(b=counsel, payload=reg):
        return b.client.post(
            path,
            headers=h if b is counsel else headers(b, r["item_revision"]),
            json=payload,
        )

    assert send(helper).status_code == 403
    assert (
        send(
            lead, dict(reg, selected=reg["selected"] + pack(second)["selected"])
        ).status_code
        == 412
    )
    assert (
        counsel.client.post(
            new(lead) + path[len(case) :], headers=h, json=reg
        ).status_code
        == 404
    )
    q = root + "/reviews/" + r["units"][0]["review"]["id"]
    post(helper, q + "/claim", {}, 1)
    assert send().status_code == 412
    reg["selected"][0]["revision"] = 2
    assert send().status_code == 409
    post(helper, q + "/release", {}, 2)
    reg["selected"][0]["revision"] = 3
    original = Operation.record

    def broken(op, *args, **kw):
        if op.action == "org_batch_review":
            raise RuntimeError("中断写入审计")
        return original(op, *args, **kw)

    with monkeypatch.context() as m:
        m.setattr(Operation, "record", broken)
        assert send().status_code == 503
    with runtime.db.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM material_version")) == 0
        assert (
            db.scalar(text("SELECT count(*) FROM parse_history WHERE action='ACCEPT'"))
            == 0
        )
    with ThreadPoolExecutor(max_workers=2) as pool:
        resp = list(pool.map(lambda n: send(), range(2)))
    assert data(resp[0]) == data(resp[1])
    assert send(lead).status_code == 412
    with runtime.db.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM material_version")) == 1
        row = db.execute(
            text(
                "SELECT result_ref,details FROM case_audit WHERE action='org_batch_review' AND outcome='ok'"
            )
        ).one()
        assert "合成片段" not in str(row) and "摘要" not in str(row)
    post(
        lead,
        case + "/grants/" + verify["id"] + "/revoke",
        {"reason": "收回"},
        1,
        "revoke",
        verify["id"],
    )
    assert send().status_code == 403
