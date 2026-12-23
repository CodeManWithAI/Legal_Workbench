"""合成图、独立 Neo4j 事务与隔离收件库。"""

import json
from types import SimpleNamespace

import pytest
from caseaxis import evidence_graph as graph
from caseaxis import evidence_graph_store as store
from sqlalchemy import text

from database.migrate import migrate
from tests.test_case_commands import data, info, new
from tests.test_case_team import post
from tests.test_org_access import grant
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_facts import fact_input, propose
from tests.test_org_library import make_unit, review


def sample():
    docs = {
        item: {"original_name": item + ".pdf", "sha256": item}
        for item in ("note", "receipt")
    }
    rows = {
        uid: SimpleNamespace(
            id=uid,
            item=item,
            revision=1,
            file_version_id=item,
            severity=None,
            payload={"quote": quote, "page": 1, "source": "MANUAL"},
        )
        for uid, item, quote in [
            ("A", "note", "借款人：张某，借条载明50万元。"),
            ("B", "receipt", "张某收到450,000元，未收余款。"),
        ]
    }
    op = SimpleNamespace(cid="case", viewer="member", docs=docs, rows={})
    return graph.build(op, rows)


def test_projection_and_degraded(monkeypatch):
    result = sample()
    assert {n["label"] for n in result["nodes"] if n["kind"] == "amount"} == {
        "500000 元",
        "450000 元",
    }
    assert any("否定" in n["label"] for n in result["nodes"])
    guesses = [e for e in result["edges"] if e["state"] == "candidate"]
    assert len(guesses) == 1 and guesses[0]["sources"] == ["A", "B"]
    monkeypatch.delenv("CASEAXIS_NEO4J_PASSWORD", raising=False)
    assert graph.trace(result)["engine"] == "local"
    captured = []

    def wrong(stmts):
        captured.extend(stmts)
        count = stmts[0]["parameters"]
        return {
            "errors": [],
            "results": [
                {"data": [{"row": [len(count["edges"])]}]},
                {"data": [{"row": [0, -1]}]},
                {"data": [{"row": [count["size"]]}]},
            ],
        }

    monkeypatch.setattr(store, "_commit", wrong)
    blocked = graph.trace(result)
    assert (
        blocked["paths"] == [] and blocked["warning"] and blocked["engine"] == "local"
    )
    sent = json.dumps(captured, ensure_ascii=False)
    assert not any(raw in sent for raw in ["张某", "借条", ".pdf", result["version"]])
    assert len(captured[0]["parameters"]["edges"]) == len(result["edges"]) - 1

    def missing(stmts):
        response = wrong(stmts)
        response["results"][1]["data"] = []
        return response

    monkeypatch.setattr(store, "_commit", missing)
    assert graph.trace(result)["engine"] == "local"
    # 两条不同引用同一来源的边可并存，但不得从该来源绕回自身。
    parallel = [(0, 1, 0), (0, 1, 1), (1, 2, 2)]
    assert store._expected(parallel, None) == 2
    assert store._expected(parallel, 1) == 0
    assert store._expected(parallel, 0) == 2


def test_live_graph(request, monkeypatch):
    from scripts.graph_stack import load_env

    if not request.config.getoption("--live") or not load_env():
        pytest.skip("独立 Neo4j 未配置或未开启 --live")
    for key, value in load_env().items():
        monkeypatch.setenv(key, value)
    result = sample()
    start = next(n["id"] for n in result["nodes"] if n["kind"] == "material")
    answer = graph.trace(result, start)
    assert answer["engine"] == "neo4j" and answer["paths"]
    edges = {e["id"]: e for e in result["edges"]}
    for left, right in answer["paths"]:
        assert edges[left]["from"] == start
        assert edges[left]["to"] == edges[right]["from"]
        assert all(edges[e]["state"] == "formal" for e in (left, right))
    all_paths = graph.trace(result)
    assert all_paths["engine"] == "neo4j"
    assert len(all_paths["paths"]) > len(answer["paths"])


def test_formal_scope_replay_and_audit(kit, space, monkeypatch):
    name, db = space
    lead, assistant, case, root, paths, items = kit
    migrate(name, "v14_legal")
    monkeypatch.delenv("CASEAXIS_NEO4J_PASSWORD", raising=False)

    def read(user=lead, body=None, area=root):
        return user.client.post(
            area + "/evidence-graph", headers=user.headers, json=body or {}
        )

    assert data(read())["nodes"] == []
    assert read(assistant).status_code == 403
    quotes = ["张某收到45万元。", "张某借款50万元。"]
    units = []
    for item, quote in zip(items[:2], quotes, strict=True):
        uid = make_unit(lead, root, item, quote=quote)
        review(lead, root, item, uid)
        units.append(uid)
    make_unit(lead, root, items[2], quote="未纳入原文")
    result = data(read())
    assert result["eligible"] == 2 and result["engine"] == "local"
    assert {s["id"] for s in result["sources"]} == set(
        units
    ) and "未纳入原文" not in str(result)
    focus = {"version": result["version"], "focus": result["nodes"][0]["id"]}
    assert data(read(body=focus))["version"] == result["version"]
    assert read(body=focus | {"query": "MATCH"}).status_code == 400
    assert read(body=focus, area=new(lead) + "/organization").status_code == 412
    source = root + "/retrieval/source/" + units[0]
    assert info(lead, source)["quote"] == quotes[0]
    member = info(lead, paths[0].split("/items")[0])["uploader_id"]
    g = grant(
        lead,
        case,
        member,
        "read_original",
        {"kind": "item", "ids": [items[0]], "levels": ["L2"]},
    )
    visible = data(read(assistant))
    assert len(visible["sources"]) == 1 and quotes[1] not in str(visible)
    assert read(assistant, focus).status_code == 412
    assert not any(e["state"] == "candidate" for e in visible["edges"])
    with db.connect() as conn:
        records = conn.execute(
            text("""SELECT details,result_ref FROM case_audit
            WHERE action='org_evidence_graph' AND outcome='ok'""")
        ).all()
        assert records and all(
            r.result_ref == {} and "张某" not in str(r.details) for r in records
        )

    # 模拟图计算期间主办撤权。第二次授权必须拦截原结果。
    def revoke(*_):
        post(
            lead,
            case + "/grants/" + g["id"] + "/revoke",
            {"reason": "收回"},
            1,
            "revoke",
            g["id"],
        )
        return {"engine": "local", "paths": [], "warning": None}

    with monkeypatch.context() as patch:
        patch.setattr(graph, "trace", revoke)
        assert read(assistant).status_code == 403
    assert assistant.client.get(source).status_code == 403

    # 律师确认事实的正反依据均可回查。撤回条目后不能沿用旧事实。
    approved = approve(lead, root, submit_draft(lead, root, [[u] for u in units]))
    refs = [
        info(lead, root + "/entries/" + e)["record"]["parts"][0]["id"]
        for e in approved["entries"]
    ]
    prop = propose(lead, root, refs[0], "是否全部交付")
    base = root + "/propositions/" + prop["id"]
    contrary = post(
        lead,
        base + "/uses",
        {"ref": refs[1], "direction": "反向", "purpose": "核对差额", "lawyer": True},
        1,
    )
    body = fact_input([prop["use"], contrary["id"]]) | {"statement": "金额存在差别"}
    candidate = post(lead, base + "/facts", body, 1, expected=201)
    assert not any(n["kind"] == "fact" for n in data(read())["nodes"])
    post(
        lead,
        root + "/facts/" + candidate["id"] + "/decisions",
        body | {"decision": "律师确认", "reason": "已核对", "scope": "陈述"},
        1,
    )
    current = data(read())
    labels = {e["label"] for e in current["edges"]}
    assert {"律师确认事实 · 正向", "律师确认事实 · 反向"} <= labels
    post(
        lead,
        root + "/entries/" + approved["entries"][0] + "/withdrawals",
        {"reason": "撤回核对"},
        1,
    )
    assert read(body=focus | {"version": current["version"]}).status_code == 412
    assert not any(n["kind"] == "fact" for n in data(read())["nodes"])
    before = data(read())

    def amend(*_):
        review(
            lead,
            root,
            items[0],
            units[0],
            "采纳",
            field="原文",
            value="张某收到46万元。",
        )
        return {"engine": "local", "paths": [], "warning": None}

    with monkeypatch.context() as patch:
        patch.setattr(graph, "trace", amend)
        assert read().status_code == 412
    assert read(body=focus | {"version": before["version"]}).status_code == 412
    assert lead.client.get(source).status_code == 404 and quotes[0] not in str(
        data(read())
    )
