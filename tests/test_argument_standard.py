"""AR02～05。五步标准论证使用真实业务派发、隔离数据库和合成模型回执。"""

import json
from uuid import uuid4

import pytest
from caseaxis import argument_checks, argument_scope, argument_worker
from caseaxis import argument_roles as roles
from sqlalchemy import text

from tests import test_argument_amounts as samples
from tests import test_org_library as library
from tests.test_argument_pipeline import challenge
from tests.test_argument_roles import claim, context, ref
from tests.test_arguments import db19, enable, ready  # noqa: F401
from tests.test_case_commands import headers, info, new
from tests.test_case_team import post


@pytest.fixture(autouse=True)
def standard(enable, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CASEAXIS_ARGUMENT_STANDARD", "1")
    monkeypatch.setattr(argument_scope, "local_route", lambda: samples.ROUTE)


def checks(ctx, *, clean):
    keys = [p["key"] for p in ctx["parts"]]
    refs = [ref(s) for s in ctx["sources"] if s["kind"] != "element"]
    records = []
    for i, dimension in enumerate(roles.DIMENSIONS, 1):
        missing = not clean and dimension == "sufficiency"
        records.append(
            {
                "key": f"Q{i:02}",
                "kind": "check",
                "text": "材料有待补齐" if missing else "已核对范围",
                "reason": "缺少收款确认" if missing else "与已核定位一致",
                "impact": "交付金额",
                "repair": "补查收款凭证" if missing else "",
                "status": "insufficient" if missing else "pass",
                "dimension": dimension,
                "route": "supplement" if missing else "none",
                "refs": refs,
                "parts": keys,
            }
        )
    return records


def generated(packet, route, scenario):
    """没有响应可由上一阶段复制，逐次核对各角色能读取的前序。"""
    phase, ctx = packet["phase"], packet["context"]
    keys = [p["key"] for p in ctx["parts"]]
    clean = scenario == "clean"
    expected = {
        "draft": [],
        "preread": [],
        "challenge": ["P01"],
        "response": ["P01", "A01"],
        "review": ["I01", "P01"] if clean else ["I01", "P01", "A01", "R01"],
    }
    if scenario == "limited":
        expected.update(
            followup=["P01", "A01", "R01"],
            rebuttal=["P01", "A01", "A02", "R01"],
            review=["I01", "P01", "A01", "A02", "R01", "R02"],
        )
    assert keys == expected[phase]
    envelope = samples.result(packet, route, "仅核对当前材料记载。")
    references = envelope["output"]["records"][0]["refs"]
    if phase == "draft":
        return envelope
    if phase == "preread":
        pairs = argument_checks.differences(ctx)
        assert len(pairs) <= 1
        pair = pairs[0] if pairs else None
        records = [
            {
                "kind": "precheck",
                "key": "I01",
                "text": f"差额{pair['difference_yuan']}元待核。"
                if pair
                else "独立核对收款凭证",
                "gap": "" if clean else "收款待核",
                "refs": [
                    r for r in references if not pair or r["alias"] in pair["refs"]
                ],
            }
        ]
    elif phase == "challenge":
        records = (
            []
            if clean
            else [
                challenge(refs=references, ground="identity"),
                challenge(
                    "A02",
                    text="如何核对交易对应关系？",
                    risk="major",
                    refs=references,
                    ground="identity",
                ),
            ]
        )
        if scenario == "forged":
            records[0]["origin"] = "actual"
    elif phase == "followup":
        records = [
            challenge(
                "A02",
                text="如何核实签章真实性？",
                gap="原件待核",
                ground="source",
                risk="major",
                refs=references,
            )
        ]
    elif phase in ("response", "rebuttal"):
        records = (
            []
            if scenario == "missing_response"
            else [
                {
                    "kind": "response",
                    "key": "R01",
                    "target": "A01",
                    "choice": "gap",
                    "text": "缺少收款凭证，尚待核实。",
                    "refs": references,
                }
            ]
        )
        if phase == "rebuttal":
            records[0].update(key="R02", target="A02")
        elif scenario == "limited":
            records[0].update(text="签章真实性待核，缺少原件。")
    else:
        records = checks(ctx, clean=clean)
        if scenario == "incomplete":
            records.pop()
    if ctx.get("survey"):
        envelope["output"]["directions"] = dict.fromkeys(roles.AREAS, "已检查") | {
            "程序": "范围受限"
        }
    envelope["output"]["records"] = records
    return envelope


def execute(lead, runtime, monkeypatch, path, request, scenario):
    sent = []

    def fake(packet, route, timeout):
        sent.append(packet)
        return generated(packet, route, scenario)

    monkeypatch.setattr(roles, "generate", fake)
    plan = post(
        lead,
        path + "/plans",
        request | {"route_id": "local-verified"},
        None,
        expected=201,
    )
    assert plan["can_start"] and not sent, plan["blockers"]
    body = {"confirmed": True, "plan_id": plan["plan_id"], "digest": plan["digest"]}
    job = post(lead, path + "/runs", body, None, expected=202)
    url = path + "/runs/" + job["id"]
    assert not sent and job["state"] == "QUEUED"
    expected = ["draft", "preread", "challenge", "response", "review"]
    if scenario == "limited":
        expected[4:4] = ["followup", "rebuttal"]
    if scenario == "clean":
        expected.remove("response")
    if scenario == "forged":
        expected = expected[:3]
    if scenario == "missing_response":
        expected = expected[:4]
    for index, phase in enumerate(expected, 1):
        assert argument_worker.tick(runtime), (phase, info(lead, url)["state"])
        assert len(sent) == index and sent[-1]["phase"] == phase
    assert not argument_worker.tick(runtime)
    assert len({p["step_id"] for p in sent}) == len(expected)
    assert len({p["snapshot_digest"] for p in sent}) == 1
    detail = info(lead, url)
    assert len(detail["checks"]) == 7 and detail["costs"]["settled"] == "0.000000"
    assert detail["costs"]["usage"]["input_tokens"] == 2300 * len(expected)
    return detail, sent


@pytest.mark.parametrize(
    "scenario", ["normal", "clean", "forged", "missing_response", "incomplete"]
)
def test_worker_standard(accounts, runtime, monkeypatch, space, scenario):
    lead = accounts["lead"]
    case = new(lead)
    detail, sent = execute(
        lead,
        runtime,
        monkeypatch,
        case + "/organization/arguments",
        ready(lead, case),
        scenario,
    )
    assert not detail["actual_statements"]
    with space[1].connect() as db:
        calls = db.scalar(
            text("""SELECT count(*) FROM invocation_log i JOIN argument_run r
            ON i.run_id=r.ai_run_id WHERE r.id=:id"""),
            {"id": detail["id"]},
        )
        assert calls == len(sent)
    if scenario in ("forged", "missing_response", "incomplete"):
        assert detail["state"] == "BLOCKED" and not detail["can_approve"]
        assert all(c["status"] == "not_run" for c in detail["checks"])
        assert not detail["review_set"]
        return
    assert detail["state"] == "AWAITING_REVIEW" and detail["review_current"]
    assert [c["dimension"] for c in detail["checks"]] == list(roles.DIMENSIONS)
    if scenario == "clean":
        assert [r["kind"] for r in detail["parts"]] == ["claim"]
        assert all(c["status"] == "pass" for c in detail["checks"])
        assert not detail["issues"]
    else:
        p, a, r = detail["parts"]
        assert a["origin"] == "simulated" and a["risk"] == "major"
        assert a["target"] == p["key"] and r["target"] == a["key"]
        assert (
            len(detail["issues"]) == 1 and detail["issues"][0]["route"] == "supplement"
        )


@pytest.mark.parametrize("variant", ["standard", "noise", "new", "repeat", "short"])
def test_protocol_to_five_worker_steps(accounts, runtime, monkeypatch, variant):
    """仅替换本机传输，保留预检、派发、版本、计量和入库。"""
    extended = variant != "standard"
    if extended:
        monkeypatch.setenv("CASEAXIS_ARGUMENT_LIMITED", "1")
    lead = accounts["lead"]
    case = new(lead)
    path = case + "/organization/arguments"
    calls = []

    def gateway(request, timeout):
        wire = request["packet"]
        phase, ctx = wire["phase"], wire["context"]
        assert not {"snapshot_digest", "step_id", "skill_version"} & wire.keys()
        calls.append((phase, [p["key"] for p in ctx["parts"]]))
        refs = [key for s in ctx["sources"] for key in s["sentences"]]
        base = {"refs": refs, "text": "交付证据待核。"}
        records = {
            "draft": [
                base
                | {
                    "element": "M01",
                    "alternative": "另有安排",
                    "gap": "凭证不足",
                    "condition": "需核对",
                }
            ],
            "preread": [base | {"gap": "交易待核"}],
            "challenge": [
                base
                | {"target": "P01", "risk": "normal", "impact": "交付", "gap": "缺凭证"}
            ],
            "response": [base | {"target": "A01", "choice": "gap"}],
            "review": [
                base
                | {
                    "dimension": d,
                    "status": "insufficient",
                    "parts": ["I01", "P01", "A01", "R01"],
                    "reason": "缺凭证",
                    "impact": "交付",
                    "route": "supplement",
                    "repair": "补充凭证",
                }
                for d in roles.DIMENSIONS
            ],
        }
        if extended:
            records["challenge"][0].update(
                risk="major", ground="amount", gap="差额待核"
            )
            records["response"][0]["text"] = (
                "差额仍待核。" if variant == "noise" else "代收指示与交易对应关系待核。"
            )
            records["followup"] = [
                base
                | {
                    "target": "P01",
                    "risk": "major",
                    "ground": "identity",
                    "text": "如何核实代收安排？",
                    "gap": "交易对应待核",
                    "impact": "交付判断",
                }
            ]
            if variant == "repeat":
                records["followup"] = records["challenge"]
            records["rebuttal"] = [base | {"target": "A02", "choice": "gap"}]
            if variant == "new":
                for check in records["review"]:
                    check["parts"] += ["A02", "R02"]
        return {
            "model": samples.ROUTE["model"],
            "version": samples.ROUTE["version"],
            "input_tokens": 100,
            "output_tokens": 50,
            "content": json.dumps(
                {"records": records[phase], "uncovered": []}
                | (
                    {"directions": dict.fromkeys(roles.AREAS, "已检查")}
                    if ctx.get("survey")
                    else {}
                )
            ),
        }

    monkeypatch.setattr(roles, "_gateway", gateway)
    if variant == "short":
        from types import SimpleNamespace

        original = argument_worker.store_output

        def short(op, row, *args, **kwargs):
            if row.phase == "response":
                row = SimpleNamespace(**(dict(row._mapping) | {"remaining": 359}))
            return original(op, row, *args, **kwargs)

        monkeypatch.setattr(argument_worker, "store_output", short)
    mode = {"mode": "limited", "max_rounds": 2} if extended else {}
    plan = post(
        lead,
        path + "/plans",
        ready(lead, case) | {"route_id": "local-verified"} | mode,
        None,
        expected=201,
    )
    job = post(
        lead,
        path + "/runs",
        {"confirmed": True, "plan_id": plan["plan_id"], "digest": plan["digest"]},
        None,
        expected=202,
    )
    for _ in range({"new": 7, "repeat": 6}.get(variant, 5)):
        assert argument_worker.tick(runtime), (
            calls,
            info(lead, path + "/runs/" + job["id"])["stop_reason"],
        )
    assert not argument_worker.tick(runtime)
    detail = info(lead, path + "/runs/" + job["id"])
    if extended:
        assert len(detail["directions"]) == 7 and detail["round"] == (
            2 if variant == "new" else 1
        )
        assert len(detail["steps"]) == 7 and detail["mode"] == "limited"
    if variant == "short":
        assert "追问时间不足，预留独审时间" in detail["uncovered"]
        assert "仍有未执行的交锋检查" in detail["blockers"]
    assert calls[:4] == [
        ("draft", []),
        ("preread", []),
        ("challenge", ["P01"]),
        ("response", ["P01", "A01"]),
    ]
    if variant == "new":
        assert calls[4:] == [
            ("followup", ["P01", "A01", "R01"]),
            ("rebuttal", ["P01", "A01", "A02", "R01"]),
            ("review", ["I01", "P01", "A01", "A02", "R01", "R02"]),
        ]
    else:
        assert calls[-1] == ("review", ["I01", "P01", "A01", "R01"])
    assert detail["state"] == "AWAITING_REVIEW" and detail["review_current"]
    assert detail["parts"][1]["origin"] == "simulated"
    assert len(detail["checks"]) == 7 and all(
        c["status"] == "insufficient" for c in detail["checks"]
    )
    assert detail["costs"]["usage"] == {
        "input_tokens": 100 * len(calls),
        "output_tokens": 50 * len(calls),
    }
    assert not detail["can_approve"]


def test_dedicated_difference_from_originals_through_worker(
    accounts, space, runtime, request, monkeypatch
):
    """两份多句合成原件。检测已计量的漏引失败和逐条引用通过后的独立终审。"""
    monkeypatch.setattr(
        samples,
        "QUOTES",
        ("原件留存。借条记载64万元。", "回单记载57万元。用途待查。", "范围外13万元。"),
    )
    monkeypatch.setattr(library, "material", samples.amount_files)
    kit = library.prepare_kit(accounts, space, runtime, request)
    lead, assistant, case, root, _, _ = kit
    units, fact = samples.evidence(kit)
    path = root + "/arguments"
    pair = {
        "text": "差额70000.00元待核。",
        "gap": "向双方核对收付流水。",
        "refs": ["E01.2", "E02.1"],
    }
    note = {
        "text": "借条记载64万元。",
        "gap": "核对签名和签署时间。",
        "refs": ["E01.2"],
    }
    for fault, reason in (
        ("one-sided", "GAP_EVIDENCE"),
        ("repeated", "GAP_REPEATED"),
        ("omitted", "GAP_MISSING"),
        ("storage-record", "GAP_MISSING"),
        ("storage-ref", "GAP_EVIDENCE"),
        ("ok", None),
    ):
        # 各反例独立确认要件与快照，不在受阻的同一底稿上重复派发。
        req = ready(
            lead, case, fact_ids=[fact], support_ids=units[:1], counter_ids=units[1:2]
        )
        calls = []

        def gateway(request, timeout, fault=fault, calls=calls):
            phase = request["packet"]["phase"]
            ctx = request["packet"]["context"]
            calls.append(phase)
            assert samples.QUOTES[2] not in str(ctx)
            assert ctx["differences"][0]["sentence_refs"] == pair["refs"]
            refs = [key for s in ctx["sources"] for key in s["sentences"]]
            if phase == "draft":
                records = [
                    {
                        "text": "限于文书记载。",
                        "element": "M01",
                        "alternative": "尚缺交易对应依据。",
                        "condition": "须回查原件。",
                        "gap": "核实交易。",
                        "refs": refs,
                    }
                ]
            elif phase == "preread":
                assert not ctx["parts"]
                schema = json.loads(request["system"].split("JSON Schema。")[-1])
                (slot,) = schema["then"]["properties"]["records"]["prefixItems"]
                assert slot["properties"]["refs"]["items"]["enum"] == pair["refs"]
                law = {
                    "text": "适用条件待查。",
                    "gap": "核对适用范围。",
                    "refs": [next(k for k in refs if k.startswith("L"))],
                }
                records = [pair, note, law]
                if fault == "one-sided":
                    records[1] = note | {"text": "仅供拒收测试。" + pair["text"]}
                if fault == "repeated":
                    records.append(pair)
                if fault == "omitted":
                    records.pop(0)
            elif phase == "challenge":
                records = [
                    {
                        "text": "交易对应关系如何核实？",
                        "target": "P01",
                        "impact": "影响金额判断。",
                        "risk": "major",
                        "gap": "待查交易号。",
                        "refs": pair["refs"],
                    }
                ]
            elif phase == "response":
                records = [
                    {
                        "text": "暂缺完整流水，保留争议。",
                        "target": "A01",
                        "choice": "gap",
                        "refs": pair["refs"],
                    }
                ]
            else:
                assert phase == "review"
                keys = [part["key"] for part in ctx["parts"]]
                assert keys == ["I01", "I02", "I03", "P01", "A01", "R01"]
                assert ctx["parts"][0]["refs"] == pair["refs"]
                records = [
                    {
                        "text": "仍有疑点。",
                        "dimension": d,
                        "status": "insufficient",
                        "parts": keys,
                        "refs": refs,
                        "reason": "需核对交易关系。",
                        "impact": "影响主张范围。",
                        "route": "supplement",
                        "repair": "调取流水。",
                    }
                    for d in roles.DIMENSIONS
                ]
            return {
                "model": samples.ROUTE["model"],
                "version": samples.ROUTE["version"],
                "input_tokens": 357,
                "output_tokens": 92,
                "content": json.dumps({"records": records, "uncovered": []}),
            }

        monkeypatch.setattr(roles, "_gateway", gateway)
        if fault in ("storage-record", "storage-ref"):
            original = roles.generate

            def altered(packet, route, timeout, original=original, fault=fault):
                reply = original(packet, route, timeout)
                if packet["phase"] == "preread":
                    records = reply["output"]["records"]
                    if fault == "storage-record":
                        records.pop(0)
                    else:
                        removed = records[0]["refs"].pop()
                        assert removed["alias"] == "E02"
                return reply

            monkeypatch.setattr(roles, "generate", altered)
        plan = post(
            lead,
            path + "/plans",
            req | {"route_id": "local-verified"},
            None,
            expected=201,
        )
        assert (
            plan["can_start"]
            and plan["differences"][0]["difference_yuan"] == "70000.00"
        )
        job = post(
            lead,
            path + "/runs",
            {"plan_id": plan["plan_id"], "digest": plan["digest"], "confirmed": True},
            None,
            expected=202,
        )
        url = path + "/runs/" + job["id"]
        for _ in range(2 if reason else 5):
            assert argument_worker.tick(runtime), (
                calls,
                info(lead, url)["stop_reason"],
            )
        assert not argument_worker.tick(runtime)
        detail = info(lead, url)
        assert detail["costs"]["usage"] == {
            "input_tokens": len(calls) * 357,
            "output_tokens": len(calls) * 92,
        }
        assert (
            not detail["can_approve"] and detail["differences"] == plan["differences"]
        )
        if reason:
            assert calls == ["draft", "preread"]
            assert detail["state"] == "BLOCKED" and reason in detail["stop_reason"]
            assert not detail["preread"] and "仅供拒收测试" not in str(detail)
            assert [r["key"] for r in detail["parts"]] == ["P01"]
            with space[1].connect() as db:
                assert not db.scalar(
                    text(
                        "SELECT 1 FROM argument_part WHERE run_id=:id AND kind='precheck'"
                    ),
                    {"id": job["id"]},
                )
            if fault == "storage-ref":
                assert "第1条" in detail["stop_reason"]
            if fault in ("storage-record", "storage-ref"):
                monkeypatch.setattr(roles, "generate", original)
            continue
        assert calls == ["draft", "preread", "challenge", "response", "review"]
        assert detail["state"] == "AWAITING_REVIEW" and detail["review_current"]
        assert len(detail["checks"]) == 7
        assert [p["refs"] for p in detail["preread"]] == [
            ["E01", "E02"],
            ["E01"],
            ["L01"],
        ]
        assert [p["text"] for p in detail["preread"]] == [
            pair["text"],
            note["text"],
            "适用条件待查。",
        ]
        for alias in detail["preread"][0]["refs"]:
            loc = url + "/sources/" + alias
            assert info(lead, loc) == next(
                s for s in plan["sources"] if s["alias"] == alias
            )
            assert assistant.client.get(loc).status_code in (403, 404)


def test_verified_statement_separate_from_hypothesis(
    accounts, space, runtime, request, monkeypatch
):
    original = "合成请求方：回单记载57万元。"
    monkeypatch.setattr(
        samples, "QUOTES", ("借条记载64万元。", original, "范围外13万元。")
    )
    monkeypatch.setattr(library, "material", samples.amount_files)
    kit = library.prepare_kit(accounts, space, runtime, request)
    lead, _, case, root, _, _ = kit
    units, fact = samples.evidence(kit)
    req = ready(
        lead, case, fact_ids=[fact], support_ids=units[:1], counter_ids=units[1:2]
    )
    path = root + "/arguments"
    actual = {
        "unit_id": units[1],
        "speaker": req["opponent"],
        "confirmed": True,
        "quote": original,
    }
    for invalid in (
        {"unit_id": units[2]},
        {"speaker": "另一人"},
        {"confirmed": False},
        {"quote": "回单记载57万元。"},
    ):
        bad = req | {
            "actual_statements": [actual | invalid],
            "route_id": "local-verified",
        }
        resp = lead.client.post(path + "/plans", json=bad, headers=headers(lead))
        assert resp.status_code in (400, 404, 422)
    detail, sent = execute(
        lead,
        runtime,
        monkeypatch,
        path,
        req | {"actual_statements": [actual]},
        "normal",
    )
    assert detail["state"] == "AWAITING_REVIEW"
    assert (
        len(detail["actual_statements"]) == 1
        and detail["actual_statements"][0]["quote"] == original
    )
    assert [p.get("origin") for p in detail["parts"] if p["kind"] == "challenge"] == [
        "simulated"
    ]
    for packet in sent:
        actuals = packet["context"]["actual_statements"]
        if packet["phase"] == "challenge":
            assert packet["context"]["sources"][0]["alias"] == actuals[0]["alias"]
            assert len(packet["context"]["sources"]) == len(
                sent[0]["context"]["sources"]
            )
        assert len(actuals) == 1 and actuals[0]["speaker"] == req["opponent"]
        assert (
            actuals[0]["confirmed"]
            and actuals[0]["quote"] == original
            and "unit_id" not in actuals[0]
        )
        assert "范围外13万元" not in str(packet)


@pytest.mark.parametrize("reverse", [True, False])
def test_review_disallows_shared_transaction_error(reverse):
    ctx = context()
    for src, serial in zip(ctx["sources"][2:4], ("TX001", "TX002"), strict=True):
        src["text"] = "交易编号：" + serial + "，金额57万元。"
    refs = [ref(s) for s in ctx["sources"] if s["alias"].startswith("E")]
    shared = "两条记载为同一笔交易。"
    prior = {
        "kind": "precheck",
        "key": "I01",
        "text": "交易号不同",
        "gap": "交易对应待核",
        "refs": refs,
    }
    parties = [
        claim(ctx) | {"text": shared},
        challenge(refs=refs, text=shared, transaction="E01", ground="identity"),
        {
            "kind": "response",
            "key": "R01",
            "target": "A01",
            "choice": "support",
            "text": shared,
            "refs": refs,
        },
    ]
    ctx["parts"] = [prior, *(reversed(parties) if reverse else parties)]
    request = roles.prepare(uuid4(), "a" * 64, "review", ctx)
    out = samples.result(request, samples.ROUTE, "")["output"]
    out["records"] = checks(ctx, clean=True)
    with pytest.raises(ValueError, match="INVALID_ROLE_RESULT"):
        roles.validate(request, out)
    out["records"][-1].update(
        status="issue",
        route="verify_fact",
        reason="双方误认交易",
        repair="分别核对两笔交易编号。",
    )
    assert roles.validate(request, out)["records"][-1]["status"] == "issue"


def test_limited_only_with_explicit_switch_and_round_cap(accounts, monkeypatch):
    from tests.test_reasoning import fail

    lead = accounts["lead"]
    case = new(lead)
    path = case + "/organization/arguments/plans"
    req = ready(lead, case) | {
        "mode": "limited",
        "max_rounds": 2,
        "route_id": "local-verified",
    }
    monkeypatch.delenv("CASEAXIS_ARGUMENT_LIMITED", raising=False)
    fail(lead, path, req, 422)
    monkeypatch.setenv("CASEAXIS_ARGUMENT_LIMITED", "1")
    for bad in [1, 3, True]:
        fail(lead, path, req | {"max_rounds": bad}, 422)
    fail(lead, path, req | {"mode": "practice"}, 422)
    plan = post(lead, path, req, None, expected=201)
    monkeypatch.delenv("CASEAXIS_ARGUMENT_LIMITED")
    fail(
        lead,
        case + "/organization/arguments/runs",
        {"plan_id": plan["plan_id"], "digest": plan["digest"], "confirmed": True},
        412,
    )
