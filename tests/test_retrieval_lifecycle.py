"""AT-37 和补建生命周期。使用隔离数据库及可计数的编码器。"""

from caseaxis import retrieval_index as worker
from caseaxis import retrieval_rank as rank
from caseaxis.operations import Operation
from sqlalchemy import text

from database.migrate import migrate
from tests.test_case_commands import data, headers, info
from tests.test_case_team import post
from tests.test_org_library import make_unit, prepare_kit, review
from tests.test_retrieval import Local


def test_transition(kit, accounts, space, runtime, monkeypatch, request):
    lead, _, case, root, _, items = kit
    _, _, case2, root2, _, docs2 = prepare_kit(accounts, space, runtime, request)
    other = make_unit(lead, root2, docs2[0], quote="乙案原文")
    review(lead, root2, docs2[0], other)
    base = root + "/retrieval/"
    item = items[0]
    before = "借款凭证" * 90 + "收到45万元" + "。" * 90
    after = before.replace("45万", "46万")
    first = make_unit(lead, root, item, quote=before)
    review(lead, root, item, first)
    fixed = make_unit(lead, root, item, quote="其他消息不重算")
    review(lead, root, item, fixed)
    name, db = space

    def counts():
        with db.connect() as c:
            return [
                c.scalar(text("SELECT count(*) FROM " + table))
                for table in (
                    "file_version",
                    "review_revision",
                    "source_anchor",
                    "content_unit_version",
                    "material_part",
                    "ai_run",
                )
            ]

    initial = counts()
    migrate(name, "v13_retrieval")
    assert initial == counts()

    def build():
        return data(lead.client.post(base + "build", headers=headers(lead), json={}))

    def search(q):
        return data(
            lead.client.post(base + "search", headers=lead.headers, json={"q": q})
        )

    def drain():
        for _ in range(10):
            if not worker.process_one(runtime):
                return
        raise AssertionError("未收敛")

    calls = []

    def encode(values):
        calls.extend(values)
        return "model-v1", [[] for _ in values]

    for module in (worker, rank):
        monkeypatch.setattr(module, "embed", encode)
        monkeypatch.setattr(module, "Store", Local)
    build()
    with db.begin() as c:
        assert (
            c.scalar(
                text("SELECT count(*) FROM retrieval_job WHERE case_id=:cid"),
                {"cid": case2.split("/")[-1]},
            )
            == 0
        )
        c.execute(
            text(
                "UPDATE retrieval_job SET state='working',lease=now()-interval '1 day' WHERE item_id=:id"
            ),
            {"id": item},
        )
    drain()
    assert initial == counts()
    assert calls.count("其他消息不重算") == 1 and calls.count("乙案原文") == 0
    assert len([s for s in calls if "45万" in s]) == 2
    saved = search("45万元")
    assert [r["id"] for r in saved["rows"]] == [first]
    assert info(lead, base + "packs/" + saved["pack"])["rows"][0]["quote"] == before
    old = info(lead, case)
    body = {"case_no": old["case_no"]}
    trash = data(
        lead.client.post(
            case + "/trash", headers=headers(lead, old["revision"]), json=body
        )
    )
    assert lead.client.get(base + "packs/" + saved["pack"]).status_code == 404
    data(
        lead.client.post(
            case + "/restore", headers=headers(lead, trash["revision"]), json=body
        )
    )

    def fail(*args, **kw):
        raise OSError()

    with monkeypatch.context() as m:
        m.setattr(Operation, "record", fail)
        assert lead.client.get(base + "source/" + first).status_code == 503
        assert lead.client.get(base + "packs/" + saved["pack"]).status_code == 503
    assert (
        lead.client.post(
            base + "search", headers=lead.headers, json={"q": "45万", "cursor": "old"}
        ).status_code
        == 422
    )
    build()
    revised = review(lead, root, item, first, "采纳", value=after)["unit"]
    assert lead.client.get(base + "source/" + first).status_code == 404
    assert info(lead, base + "source/" + first + "?pack=" + saved["pack"])["history"]
    review(lead, root, item, revised)
    with monkeypatch.context() as m:
        m.setattr(Local, "put", fail)
        drain()
    assert info(lead, base + "status")["counts"]["失败"] == 1
    assert search("46万")["paths"]["semantic"] == "向量未就绪"
    calls.clear()
    build()
    drain()
    build()
    drain()
    assert [v for v in calls if "46万元" in v] == [v for _, v in rank.windows(after)]
    assert "其他消息不重算" not in calls
    assert [r["id"] for r in search("46万")["rows"]] == [revised]
    with db.connect() as c:
        assert (
            c.scalar(
                text("SELECT count(*) FROM retrieval_window WHERE unit_id=:id"),
                {"id": first},
            )
            == 0
        )
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM org_impact WHERE target_id=:id AND cause_id=:cause"
                ),
                {"id": first, "cause": revised},
            )
            == 1
        )
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM review_revision WHERE state='采纳' AND :id=ANY(deps)"
                ),
                {"id": first},
            )
            == 1
        )
    with monkeypatch.context() as m:
        m.setattr(rank, "embed", lambda values: ("model-v2", [[]]))
        assert "模型已变更" in search("46万")["paths"]["semantic"]
    build()
    successor = accounts["successor"]
    post(
        lead,
        case + "/handover",
        {
            "new_lead_id": data(successor.session())["membership_id"],
            "reason": "按案交接",
        },
        info(lead, case)["revision"],
        "handover",
    )
    drain()
    with db.connect() as c:
        assert (
            c.scalar(
                text(
                    "SELECT count(*) FROM retrieval_job WHERE state='skipped' AND reason='案件或发起权限已变化'"
                )
            )
            == 3
        )
    assert lead.client.get(base + "packs/" + saved["pack"]).status_code in (403, 404)
    assert (
        data(
            successor.client.post(base + "build", headers=headers(successor), json={})
        )["queued"]
        == 3
    )
    drain()
    assert info(successor, base + "status")["ready"] == 2
