import pytest
from caseaxis import retrieval_index as worker
from caseaxis import retrieval_rank as rank
from caseaxis.protocol import Problem
from sqlalchemy import text

from database.migrate import migrate
from tests.test_intake_flow import data, headers, info, post
from tests.test_org_library import grant, make_unit, review


def test_paths(monkeypatch):
    q, accept = rank.criteria(
        {
            "q": "借款交付",
            "filters": {
                "min": "450000",
                "max": "450000",
                "from": "2025-02-01",
                "to": "2025-02-02",
                "person": "李某",
            },
        }
    )
    assert accept("李某 2025年2月1日 45万元")
    assert accept("李某 2025-02-02 450,000元")
    assert not accept("李某 2025-02-03 45万")
    assert not accept("李某 2025-02-01 45元")
    with pytest.raises(Problem):
        rank.criteria({"q": "借款", "filters": {"min": "500", "max": "450"}})
    assert (
        rank.bm25("借条", {"a": ["借条"], "b": ["借条", "金额"]})["a"]
        > rank.bm25("借条", {"a": ["借条"], "b": ["借条", "金额"]})["b"]
    )
    quotes = {"a": "借款交付", "b": "余款未交", "c": "银行凭证", "d": "借款交付"}
    idx = {k: (k, rank.terms(v), "v1") for k, v in quotes.items()}
    idx["extra"] = idx["a"]
    monkeypatch.setattr(rank, "semantic", lambda *_: {"c": 0.8})
    result = rank.rank(q, quotes, idx, "test")
    hits = {r["id"]: r for r in result["rows"]}
    assert len(result["rows"]) == len(hits) == 4
    assert hits["c"]["ranks"] == {"semantic": 1}
    assert hits["b"]["reverse"]
    assert rank.structured("45万", {"a": "450000元"}) == {"a": 4}
    assert not rank.bm25("45万", {"a": rank.terms("450000元")})

    def fail(*args):
        raise RuntimeError()

    monkeypatch.setattr(rank, "semantic", fail)
    monkeypatch.setattr(rank, "rerank", fail)
    result = rank.rank(q, quotes, idx, "test")
    assert result["paths"]["semantic"] == "受阻" and result["rerank"] == "未重排"
    assert all(r["rank"] == r["fusion"] for r in result["rows"])
    assert not rank.rank("气象", quotes, idx, "test")["rows"]


class Local:
    def existing(self, keys):
        return set(keys)

    def __init__(self, name):
        self.name = name

    def ensure(self):
        pass

    def put(self, keys, vectors):
        pass

    def remove(self, keys):
        pass

    def search(self, vec, keys):
        return {}


def test_case(kit, space, runtime, monkeypatch):
    lead, assistant, case, root, paths, items = kit
    name, db = space
    base = root + "/retrieval/"
    two, one = items[:2]
    unit = make_unit(lead, root, one, quote="收到45万元")
    review(lead, root, one, unit)
    pending = make_unit(lead, root, one, quote="余款未交")
    other = make_unit(lead, root, two, quote="借条载明50万元")
    review(lead, root, two, other)
    migrate(name, "v13_retrieval")
    assert not worker.process_one(runtime)
    encoded = []

    def encode(texts):
        encoded.extend(texts)
        return "generation-1", [[] for _ in texts]

    for module in (worker, rank):
        monkeypatch.setattr(module, "embed", encode)
        monkeypatch.setattr(module, "Store", Local)

    def query(actor, path="search", q="借款交付"):
        return actor.client.post(base + path, headers=actor.headers, json={"q": q})

    assert query(assistant).status_code == 403
    member = info(lead, paths[0].split("/items")[0])["uploader_id"]
    g = grant(
        lead,
        case,
        member,
        "read_original",
        {"kind": "item", "ids": [one], "levels": ["L2"]},
    )
    assert query(assistant, "review").status_code == 403
    assert (
        assistant.client.post(
            base + "build", headers=headers(assistant), json={}
        ).status_code
        == 403
    )
    assert info(assistant, base + "status")["eligible"] == 1
    assert (
        data(lead.client.post(base + "build", headers=headers(lead), json={}))["queued"]
        == 3
    )
    assert (
        data(lead.client.post(base + "build", headers=headers(lead), json={}))["queued"]
        == 0
    )
    while worker.process_one(runtime):
        pass
    assert info(lead, base + "status")["ready"] == 2
    assert info(lead, base + "status?layer=review")["ready"] == 1
    result = data(query(lead))
    assert {h["id"] for h in result["rows"]} == {unit, other}
    assert "余款未交" not in str(result)
    only = data(query(lead, q="载明"))["rows"]
    assert len(only) == 1 and only[0]["ranks"] == {"keyword": 1}
    amount = data(query(lead, q="450000元"))["rows"]
    assert len(amount) == 1 and amount[0]["ranks"] == {"structured": 1}
    limited_amount = data(
        lead.client.post(
            base + "search",
            headers=lead.headers,
            json={"q": "借款交付", "filters": {"min": "450000", "max": "450000"}},
        )
    )
    assert [h["id"] for h in limited_amount["rows"]] == [unit]
    limited = data(query(assistant))
    assert [h["id"] for h in limited["rows"]] == [unit]
    assert not limited["rows"][0]["entry"]
    assert assistant.client.get(base + "packs/" + result["pack"]).status_code == 404
    assert assistant.client.get(base + "source/" + other).status_code == 404
    assert lead.client.get(base + "source/" + pending).status_code == 404
    assert (
        lead.client.get(
            base + "source/" + pending + "?pack=" + result["pack"]
        ).status_code
        == 404
    )
    leads = data(query(lead, "review", "余款"))
    assert "pack" not in leads and [h["id"] for h in leads["rows"]] == [pending]
    assert info(lead, base + "review-source/" + pending)["quote"] == "余款未交"
    review(lead, root, one, pending)
    assert not data(query(lead, "review", "余款"))["rows"]
    assert worker.process_one(runtime)
    assert encoded.count("余款未交") == 1
    assert info(lead, base + "source/" + pending)["quote"] == "余款未交"
    assert info(lead, base + "status?layer=review")["eligible"] == 0
    assert info(lead, base + "status")["ready"] == 3
    review(lead, root, one, unit, "退回")
    assert lead.client.get(base + "source/" + unit).status_code == 404
    assert info(lead, base + "source/" + unit + "?pack=" + result["pack"])["history"]
    from tests.test_case_commands import new

    foreign = new(lead) + "/organization/retrieval/"
    assert lead.client.get(foreign + "packs/" + result["pack"]).status_code == 404
    assert lead.client.get(foreign + "source/" + pending).status_code == 404
    post(
        lead,
        case + "/grants/" + g["id"] + "/revoke",
        {"reason": "收回"},
        1,
        "revoke",
        g["id"],
    )
    assert assistant.client.get(base + "packs/" + limited["pack"]).status_code == 403
    assert assistant.client.get(base + "source/" + unit).status_code == 403
    with db.connect() as conn:
        assert "余款未交" not in str(
            conn.execute(text("SELECT manifest FROM retrieval_pack")).all()
        )
        assert "借款交付" not in str(
            conn.execute(
                text(
                    "SELECT details,result_ref FROM case_audit WHERE action='org_retrieve'"
                )
            ).all()
        )
