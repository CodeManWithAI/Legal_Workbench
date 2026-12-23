"""真实挖掘送核只生成候选，沿用律师确认及图谱投影。"""

from uuid import uuid4

from sqlalchemy import text

from database.migrate import migrate
from tests.test_case_commands import data, info, new
from tests.test_evidence_mining import advance, load, request, start
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_library import search


def test_send_for_verification(kit, runtime, space):
    lead, assistant, _, root, _, _ = kit
    name, admin = space
    migrate(name, "v16_mining")
    units = load(kit)
    groups = [[uid] for uid in units]
    entries = approve(lead, root, submit_draft(lead, root, groups))["entries"]
    parts = [info(lead, root + "/entries/" + e)["record"]["parts"][0] for e in entries]
    refs = {p["unit_id"]: p["id"] for p in parts}
    path = start(lead, root + "/mining")
    waiting = advance(runtime, lead, path, "WAITING")
    data(request(lead, path + "/decision", {"choice": "skip"}, waiting["revision"]))
    run = info(lead, path)["run"]
    assert not run.get("fact_link")
    branch = next(b for b in run["branches"] if b["skill"] == "C05")
    finding = branch["findings"][0]
    target = {"branch_id": branch["id"], "index": 0}
    body = {
        **target,
        "statement": "借条与回单分别记载32万元和27.8万元",
        "event": "2026年11月12日",
        "sources": [
            {"ref": refs[c["id"]], "direction": "正向"} for c in finding["refs"]
        ],
    }
    version = run["revision"]
    url = path + "/fact"
    assert request(lead, url, body, version).status_code == 404
    migrate(name, "v17_fact_link")
    migrate(name, "v17_fact_link")
    assert info(lead, path)["run"]["fact_link"]
    assert request(lead, url, body, version).status_code == 409
    for decision in ("采纳", "退回", "采纳"):
        review = target | {"decision": decision, "reason": "对照记载"}
        version = data(request(lead, path + "/review", review, version))["revision"]
        if decision == "退回":
            assert request(lead, url, body, version).status_code == 409
    assert request(assistant, url, body, version).status_code in (403, 404)
    other = new(lead) + "/organization/mining/" + run["id"] + "/fact"
    assert request(lead, other, body, version).status_code == 404
    assert request(lead, url, body, version - 1).status_code == 412
    assert (
        request(lead, url, body | {"sources": body["sources"][:1]}, version).status_code
        == 422
    )
    wrong = [body["sources"][0], {"ref": parts[2]["id"], "direction": "正向"}]
    assert request(lead, url, body | {"sources": wrong}, version).status_code == 422
    with admin.connect() as db:
        for table in (
            "fact_version",
            "proposition",
            "evidence_use",
            "mining_fact_link",
        ):
            assert not db.scalar(text(f"SELECT count(*) FROM {table}"))
    key = uuid4()
    saved = data(request(lead, url, body, version, key=key))
    assert saved == data(request(lead, url, body, version, key=key))
    assert request(lead, url, body, saved["revision"]).status_code == 409
    updated = info(lead, path)["run"]
    linked = next(b for b in updated["branches"] if b["id"] == branch["id"])
    assert linked["findings"][0]["proposition"] == saved["id"]
    prop = info(lead, root + "/propositions/" + saved["id"])
    assert prop["record"]["event"] == body["event"]
    facts = [r for r in prop["relations"] if r["kind"] == "fact"]
    assert len(facts) == 1 and facts[0]["state"] == "候选" and not facts[0]["premise"]
    uses = [r for r in prop["relations"] if r["kind"] == "use"]
    assert len(uses) == 2 and all(u["state"] == "待核实" for u in uses)
    assert {u["quote"] for u in uses} == {r["quote"] for r in finding["refs"]}
    for use in uses:
        original = info(lead, root + "/refs/" + use["ref"])
        assert use["quote"] in original["part"]["quote"]
    graph = root + "/evidence-graph"
    assert not any(n["kind"] == "fact" for n in data(request(lead, graph, {}))["nodes"])
    decision = {
        "decision": "律师确认",
        "reason": "对照两份原文",
        "scope": "仅限原文记载",
        "uses": facts[0]["uses"],
        "statement": body["statement"],
    }
    verify = root + "/facts/" + facts[0]["id"] + "/decisions"
    assert request(lead, verify, decision, 1).status_code == 409
    result = data(request(lead, verify, decision | {"verify_uses": True}, 1))
    assert info(lead, root + "/facts/" + result["id"])["record"]["premise"]
    projected = data(request(lead, graph, {}))
    fact = next(n for n in projected["nodes"] if n["kind"] == "fact")
    assert fact["label"] == body["statement"]
    assert {e["sources"][0] for e in projected["edges"] if e["to"] == fact["id"]} == {
        c["id"] for c in finding["refs"]
    }
    assert info(lead, path)["run"]["state"] == "STALE"
    assert request(lead, url, body, saved["revision"]).status_code == 412
    with admin.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM mining_fact_link")) == 1
        audit = db.execute(
            text("""SELECT details,result_ref FROM case_audit
            WHERE action='org_mining_fact' AND outcome='ok'""")
        ).one()
        assert audit.details["branch"] == branch["id"]
        assert body["statement"] not in str(audit)
    data(
        request(
            lead,
            root + "/entries/" + entries[0] + "/withdrawals",
            {"reason": "有更正"},
            1,
        )
    )
    rows = search(lead, root, view="workspace")["records"]
    assert not next(r for r in rows if r["id"] == result["id"])["premise"]
