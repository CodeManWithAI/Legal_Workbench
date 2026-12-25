"""V0.6-5 纯引擎验证，只使用本文件定义的合成片段。"""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from caseaxis import evidence_graph, mining
from caseaxis import mining_engine as engine
from caseaxis.operations import digest


def sources(*quotes):
    return [
        {"id": f"u{i}", "item_id": f"d{i}", "quote": q, "revision": 1}
        for i, q in enumerate(quotes)
    ]


def run(skill, inputs, **options):
    result = engine.analyze(skill, inputs, **options)
    assert engine.validate_result(result, inputs, skill=skill)
    return result


def test_live_local_bge(request):
    if not request.config.getoption("--live"):
        pytest.skip("真实 BGE-M3 需 --live")
    if not engine.model_available():
        pytest.skip("缺少本地 BGE-M3 模型")
    inputs = sources(
        "甲确认已收到借款人归还的人民币九万元。",
        "甲说借款人归还的九万元已经收到了。",
        "双方约定在周三下午三点讨论下一年的会议安排。",
    )
    answer = run("C06", inputs, mode="bge")
    assert answer["engine"].startswith("bge-m3/")
    assert answer["status"] == "FOUND"
    assert len(answer["findings"]) == 1
    assert {r["id"] for r in answer["findings"][0]["refs"]} == {"u0", "u1"}


def sample():
    return sources(
        "甲签字确认：借条载明借款 38.25 万元。",
        "收款人甲，转账金额 365,000.10 元，交易编号 T123。",
        "另有款项由乙代收，可能是投资款，未注明用途。",
        "另笔转账 17,499.90 元，交易编号 T678。",
    )


def test_all_branches_and_one_followup():
    data = sample()
    graph = {
        "edges": [
            {"state": "candidate", "sources": ["u1", "u2"]},
            {"state": "candidate", "sources": ["u2", "outside"]},
        ]
    }
    before = deepcopy(data)
    results = [
        run(k, data, graph=graph, question="是否已交付借款？") for k in engine.SKILLS
    ]
    assert {r["status"] for r in results} == {"FOUND"}
    assert "17,499.90" in results[2]["findings"][0]["text"]
    assert results[3]["findings"][0]["text"] == engine.MESSAGES["graph"]
    tasks = engine.suggest(results + results)
    assert {t["skill"] for t in tasks} == {"C10", "C06"}
    assert len(tasks) == 2
    extra = [run(t["skill"], data, followup=t) for t in tasks]
    assert engine.suggest(extra) == []
    payment = next(r for r in extra if r["skill"] == "C10")
    assert [r["id"] for r in payment["findings"][0]["refs"]] == ["u0", "u1", "u3"]
    assert data == before
    data[0]["quote"] = "借条载明365000.10元。"
    assert not engine.validate_result(results[2], data)
    assert "17,499.90" not in run("C05", data)["findings"][0]["text"]
    with pytest.raises(ValueError):
        run("C10", data, followup=next(t for t in tasks if t["skill"] == "C10"))


def test_no_decision_from_repeated_source_or_untrusted_fields():
    data = sources("借款 10 万元。", "转账 8 万元。")
    data[1]["item_id"] = data[0]["item_id"]
    data[1]["name"] = "收到转账 3 万元"
    data[0]["upstream"] = "收据，交易号 X1111，代收 10 万元"
    assert run("C05", data)["status"] == "UNCOVERED"
    assert run("C11", data)["status"] == "NO_HIT"
    assert engine.suggest([run(k, data) for k in engine.SKILLS]) == []
    with pytest.raises(ValueError):
        run("C06", [data[0], data[0]])
    with pytest.raises(ValueError):
        run("C03", [{**data[0], "history": True}])
    with pytest.raises(ValueError):
        run("C03", data, mode="remote")
    with pytest.raises(ValueError):
        run("C05", data, followup={"skill": "C06"})


def test_explicit_denial_and_promise_do_not_supply_payment_proof():
    data = sources("尚未收到转账 800 元。", "承诺下周转账 800 元。", "我欠款 800 元。")
    assert (
        run("C03", data, question="尚未收到转账")["findings"][0]["refs"][0]["id"]
        == "u0"
    )
    assert run("C04", data)["findings"][0]["refs"][0]["id"] == "u0"
    assert run("C10", data)["findings"][0]["text"] == engine.MESSAGES["no_receipt"]
    assert run("C05", data)["status"] == "NO_HIT"


def test_aligned_transaction_fields():
    data = sources(
        "交易编号 ABC001，2026-01-01，付款人甲方，已支付 9,000.50 元。",
        "交易编号 ABC001，2026年1月2日，付款人乙方，尚未支付 9000 元。",
    )
    results = run("C05", data)
    assert {f["text"] for f in results["findings"]} >= {
        engine.MESSAGES["dates"],
        engine.MESSAGES["statement"],
        engine.MESSAGES["person"],
    }
    assert run("C06", data)["findings"][0]["text"] == engine.MESSAGES["tx"]
    data[1]["quote"] = data[1]["quote"].replace("ABC001", "ABC002")
    assert run("C05", data)["status"] == "NO_HIT"


@pytest.mark.parametrize(
    "quote", ["转账 -1 万元", "转账 20 万美元", "转账 100 元和 500 元", "转账 10 万元"]
)
def test_avoid_ambiguous_amounts(quote):
    assert run("C05", sources("借据 100,000 元", quote))["status"] == "NO_HIT"


@pytest.mark.parametrize(
    "topic", ["已签订合同", "本人已入职", "事故导致受伤", "婚后共同生活"]
)
def test_basic_gap(topic):
    assert run("C10", sources(topic))["status"] == "FOUND"


def test_validator_rechecks_sources_calculation_and_scope():
    data = sample()
    result = run("C05", data)
    assert not engine.validate_result(result, data, skill="C10")
    for change in (
        {"covered": []},
        {"status": "NO_HIT"},
        {"uncovered": ["u0"]},
        {"engine": "demo"},
    ):
        assert not engine.validate_result({**result, **change}, data)
    for change in ({"hypothesis": False}, {"text": "相差 2 元"}, {"refs": []}):
        edited = deepcopy(result)
        edited["findings"][0].update(change)
        assert not engine.validate_result(edited, data)
    for change in ({"id": "other"}, {"quote": "借条载明借款38.25万元"}, {"quote": ""}):
        edited = deepcopy(result)
        edited["findings"][0]["refs"][0].update(change)
        assert not engine.validate_result(edited, data)


def test_bge_outage_does_not_use_lab_data(monkeypatch):
    monkeypatch.setattr(engine.semantic_input, "mining_related", lambda texts, groups: ({}, None))
    result = run("C06", sample(), mode="bge")
    assert result["status"] == "PARTIAL"
    assert result["engine"] == "rules"
    assert not result["findings"]
    assert "失败" in result["reason"]


def test_full_plan_independent_of_graph_display(monkeypatch):
    op = SimpleNamespace(
        cid="case", viewer="lead", case=SimpleNamespace(revision=1), rows={},
        docs={d: {"original_name": d, "sha256": d} for d in ("a", "b")},
    )
    rows = {
        f"{i:03}": SimpleNamespace(
            id=f"{i:03}", item="a" if i < 379 else "b", revision=1,
            file_version_id="v1", severity=None,
            payload={"quote": "已确认履行" if i == 379 else f"记录{i}"},
        )
        for i in range(1, 380)
    }
    monkeypatch.setattr(evidence_graph, "scope", lambda workspace, review: rows if not review else {})
    display = evidence_graph.build(op)
    assert len(display["sources"]) == 200 and display["omitted"] == 179
    plan, graph = mining.snapshot(op)
    assert plan["version"] != digest(["mining.v1", display["version"], 1])
    assert plan["eligible"] == len(plan["sources"]) == 379 and plan["omitted"] == 0
    for skill in engine.SKILLS:
        result = run(skill, plan["sources"], graph=graph)
        assert result["covered"] == list(rows) and not result["uncovered"]
        if skill == "C03":
            assert result["findings"][0]["refs"][0]["id"] == "379"
    rows["379"].payload["quote"] = "更正版"
    assert mining.snapshot(op)[0]["version"] != plan["version"]
    # 101 至 200 段曾与图谱共用同一版本，但旧计划只展示了前 100 段。
    del_keys = list(rows)[101:]
    for key in del_keys:
        del rows[key]
    old = digest(["mining.v1", evidence_graph.build(op)["version"], 1])
    assert mining.snapshot(op)[0]["version"] != old


def test_limits_are_explicit(monkeypatch):
    assert run("C03", [])["status"] == "UNCOVERED"
    data = sources(*["已确认履行"] * 101)
    visited = []
    direction = engine._direction

    def collect(*args):
        for finding in direction(*args):
            visited.append(finding["refs"][0]["id"])
            yield finding

    monkeypatch.setattr(engine, "_direction", collect)
    result = run("C03", data)
    assert len(result["findings"]) == engine.MAX_FINDINGS
    assert visited == result["covered"] == [s["id"] for s in data]
    assert result["uncovered"] == []
    assert result["status"] == "PARTIAL" and "展示" in result["reason"]
    assert run("C10", sources("超" * (engine.MAX_QUOTE + 1)))["status"] == "UNCOVERED"


def test_same_wording_does_not_trigger_followup():
    data = sources("甲确认由助理代收。", "甲确认由助理代收。")
    results = [run(skill, data) for skill in engine.SKILLS]
    assert engine.suggest(results) == []
    assert results[3]["findings"][0]["text"] == engine.MESSAGES["duplicate"]


def test_quote_bounds_and_scope_version():
    data = sources("借据" + "摘" * 1000 + "金额 3 万元。", "转账金额 25000 元。")
    result = run("C05", data)
    assert "5,000.00" in result["findings"][0]["text"]
    assert result["findings"][0]["refs"][0]["quote"] in data[0]["quote"]
    # 尝试把转账引文裁成金额的后几位并伪造差额。
    edited = deepcopy(result)
    edited["findings"][0]["refs"][1]["quote"] = "5000 元"
    edited["findings"][0]["text"] = edited["findings"][0]["text"].replace(
        "5,000", "25,000"
    )
    assert not engine.validate_result(edited, data)


def test_big_model_inputs_are_bounded(monkeypatch):
    lengths = []

    def valid_chunks(command, body, timeout):
        assert command == "mining_context.py"
        texts = body["texts"]
        assert body["groups"] == [i // 8 for i in range(136)]
        lengths.extend(map(len, texts))
        return {"links": [[135, 0]], "version": "bge-m3/mock", "count": len(texts)}

    monkeypatch.setattr(engine.semantic_input, "gateway", valid_chunks)
    data = sources(*(str(i) + "甲" * 7998 for i in range(17)))
    result = run("C06", data, mode="bge")
    assert result["status"] == "FOUND" and not result["uncovered"]
    assert [r["id"] for r in result["findings"][0]["refs"]] == ["u16", "u0"]
    assert len(lengths) == 136 and max(lengths) <= 1000


@pytest.mark.parametrize("count,links", [(2, []), (3, [[0, 3]]), (3, [[1, 1]]), (3, [[0, 1], [0, 2]])])
def test_bad_model_receipt_preserves_rules(monkeypatch, count, links):
    reply = {"links": links, "version": "bge-m3/mock", "count": count}
    monkeypatch.setattr(engine.semantic_input, "gateway", lambda *args: reply)
    result = run("C06", sources("原文相同", "另一件", "原文相同"), mode="bge")
    assert result["status"] == "PARTIAL" and result["engine"] == "rules"
    assert result["findings"][0]["text"] == engine.MESSAGES["duplicate"]


def test_live_cross_batch_bge(request):
    if not request.config.getoption("--live") or not engine.model_available():
        pytest.skip("需使用本机 BGE-M3")
    data = sources("甲确认已收到借款人归还的人民币九万元。",
                   *(f"会议安排第{i}项" for i in range(377)),
                   "甲说借款人归还的九万元已经收到了。")
    for src in data[1:-1]:
        src["item_id"] = "meeting"
    result = run("C06", data, mode="bge")
    assert result["engine"].startswith("bge-m3/") and len(result["covered"]) == 379
    assert any({r["id"] for r in f["refs"]} == {"u0", "u378"} for f in result["findings"])
