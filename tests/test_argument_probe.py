"""AR13 离线传输替身，不能读取云端账号或提交真实请求。"""

import importlib
import json
from decimal import Decimal
from itertools import permutations
from pathlib import Path

import pytest

from tests.test_argument_roles import claim, ref


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/model-gateway")
    )
    p = importlib.import_module("argument_probe")
    monkeypatch.setattr(p, "check_day", lambda: None)
    monkeypatch.setattr(
        p.providers, "resolve", lambda *a: pytest.fail("credential lookup")
    )
    return p


@pytest.fixture
def batch(probe, tmp_path):
    configs = {
        cap: probe.providers.Config(
            probe.providers.BASES[probe.ROUTES[cap].vendor][0], "offline-only"
        )
        for cap in probe.RATES
    }
    return {
        "configs": configs,
        "ledger": tmp_path / "batch.jsonl",
        "submit": lambda *a, **k: pytest.fail("unconfigured test transport"),
    }


def answer(packet, dims):
    ctx = packet["context"]
    refs = [ref(s) for s in ctx["sources"] if s["alias"].startswith("E")]
    base = {"refs": refs, "text": "差额7万元待核。"}
    rows = {
        "draft": [claim(ctx)],
        "preread": [base | {"key": "I01", "kind": "precheck", "gap": "待核"}],
        "challenge": [
            base
            | {
                "key": "A01",
                "kind": "challenge",
                "target": "P01",
                "origin": "simulated",
                "risk": "major",
                "impact": "交付",
                "gap": "待核",
            }
        ],
        "response": [
            base | {"key": "R01", "kind": "response", "target": "A01", "choice": "gap"}
        ],
        "review": [
            base
            | {
                "key": f"Q{i:02}",
                "kind": "check",
                "dimension": d,
                "parts": ["P01", "I01", "A01", "R01"],
                "status": "insufficient",
                "reason": "材料不一致",
                "impact": "交付",
                "route": "supplement",
                "repair": "核对回单",
            }
            for i, d in enumerate(dims, 1)
        ],
    }
    return {k: packet[k] for k in ("skill_version", "step_id", "snapshot_digest")} | {
        "covered": [s["alias"] for s in ctx["sources"]],
        "uncovered": [],
        "records": rows[packet["phase"]],
    }


def mock_cloud(p, seen, mode="ok"):
    def submit(url, *, deadline, key, body):
        assert key == "offline-only"
        obj = json.loads(body)
        packet = json.loads(obj["messages"][1]["content"])
        phase = tuple(p.STEPS)[len(seen)]
        seen.append((phase, [part["key"] for part in packet["parts"]]))
        assert obj["model"] == (
            "glm-5.4" if phase in {"preread", "review"} else "deepseek-flash"
        )
        assert url.endswith("/chat/completions") and "tools" not in obj
        if mode == "timeout":
            raise TimeoutError
        assert "step_id" not in packet and "snapshot_digest" not in packet
        data = json.loads(p.simulated_content(phase, "clean"))
        if mode == "quote":
            data["records"][0]["refs"][0] = {"alias": "E01", "end": 999}
        result = {"role": "assistant", "content": json.dumps(data)}
        return {
            "id": "synthetic-id",
            "model": obj["model"] if mode != "route" else "other",
            "choices": [{"finish_reason": "stop", "message": result}],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 100 if mode != "excess" else 9000,
            },
        }

    return submit


def test_batch(probe, batch):
    seen = []
    batch["submit"] = mock_cloud(probe, seen)
    probe.simulate_batch(**batch)
    assert seen == [
        ("preread", []),
        ("draft", []),
        ("challenge", ["P01"]),
        ("response", ["P01", "A01"]),
        ("review", ["I01", "P01", "A01", "R01"]),
    ]
    assert sum(Decimal(x["limit"]) for x in probe.plan().values()) == Decimal(
        "1.740800"
    )
    log = batch["ledger"].read_text(encoding="utf8")
    assert all(
        v not in log
        for v in (
            "offline-only",
            "synthetic-id",
            "quote",
            "content",
            "reasoning_content",
        )
    )
    events = [json.loads(line) for line in log.splitlines()]
    assert events[0]["template"] == "AR13.offline.5"
    assert events[0]["simulated"]
    assert events[0]["batch"] == "ar13-offline-v5"
    assert events[-1]["state"] == "complete"
    assert len(events[-2]["findings"]) == 7
    assert all(i["gap_7"] for i in events[-2]["findings"])
    with pytest.raises(FileExistsError):
        probe.simulate_batch(**batch)
    assert len(seen) == 5


@pytest.mark.parametrize("mode", ["timeout", "excess", "quote", "route"])
def test_stop(probe, batch, mode):
    seen = []
    batch["submit"] = mock_cloud(probe, seen, mode)
    with pytest.raises(probe.Refused, match="STOP_NO_RETRY"):
        probe.simulate_batch(**batch)
    states = [
        json.loads(line)["state"] for line in batch["ledger"].read_text().splitlines()
    ]
    assert states[2:] == (["metered", "rejected"] if mode == "quote" else ["pending"])
    if mode == "quote":
        assert (
            json.loads(batch["ledger"].read_text().splitlines()[-1])["reason"]
            == "REF_STRING_REQUIRED"
        )
    assert len(seen) == 1


def test_budget_before_network(probe, monkeypatch, batch):
    monkeypatch.setattr(probe, "LIMIT", Decimal(1))
    with pytest.raises(probe.Refused, match="PLAN_MISMATCH"):
        probe.simulate_batch(**batch)
    assert not batch["ledger"].exists()


def test_missing_route(probe, batch):
    batch["configs"].pop("L2")
    with pytest.raises(probe.Refused, match="CONFIG_MISSING"):
        probe.simulate_batch(**batch)
    assert not batch["ledger"].exists()


def test_payload_bound(probe):
    ctx = probe.sample()
    large_claim = claim(ctx)
    for field in ("gap", "alternative", "condition", "text"):
        large_claim[field] = "字" * 3000
    with pytest.raises(probe.Refused, match="INPUT_LIMIT"):
        probe.build("challenge", {"draft": [large_claim]})


def test_expired_day(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/model-gateway")
    )
    p = importlib.import_module("argument_probe")
    monkeypatch.setattr(p, "DAY", "2000-01-01")
    with pytest.raises(p.Refused, match="PERMIT_EXPIRED"):
        p.check_day()


def alias_answer(probe, packet):
    data = answer(packet, probe.roles.DIMENSIONS)
    for field in ("step_id", "snapshot_digest", "skill_version", "covered"):
        data.pop(field)
    for row in data["records"]:
        for field in ("key", "kind", "origin", "burden"):
            row.pop(field, None)
        row["refs"] = [r["alias"] for r in row["refs"]]
    return data


def reply(data):
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": json.dumps(data)},
            }
        ]
    }


def test_alias_round_trip(probe):
    accepted = {}
    for phase in probe.STEPS:
        packet, body = probe.build(phase, accepted)
        system, user = json.loads(body)["messages"]
        assert "records" in system["content"] and "refs" in system["content"]
        assert "sentence_refs" in system["content"]
        assert ("差额X元待核" in system["content"]) == (phase == "preread")
        assert packet["skill_version"].endswith(".5")
        wire = json.loads(user["content"])
        assert wire["differences"] == [
            {
                "element": "M01",
                "refs": ["E01", "E02"],
                "sentence_refs": ["E01", "E02"],
                "difference_yuan": "70000.00",
                "status": "pending_verification",
            }
        ]
        assert {a for src in wire["sources"] for a in src["sentences"]} == {
            "F01",
            "E01",
            "E02",
            "L01",
        }
        assert not {"step_id", "snapshot_digest", "skill_version"} & set(wire)
        assert all(isinstance(a, str) for r in wire["parts"] for a in r["refs"])
        data = alias_answer(probe, packet)
        accepted[phase] = probe.parse(packet, reply(data))
        assert accepted[phase] == answer(packet, probe.roles.DIMENSIONS)["records"]
    assert len(accepted["review"]) == 7


@pytest.mark.parametrize(
    "aliases",
    [
        ["E01", "E01"],
        ["E03"],
        ["M01"],
        [{"alias": "E01", "quote": "伪造"}],
        ["E01"],
        ["E02", "F01"],
        [],
        None,
    ],
)
def test_alias_rejects_unverified_claim(probe, aliases):
    packet, _ = probe.build("draft", {})
    data = alias_answer(probe, packet)
    data["records"][0]["refs"] = aliases
    with pytest.raises(ValueError):
        probe.parse(packet, reply(data))


def test_alias_does_not_repair_text_or_snapshot(probe):
    packet, _ = probe.build("draft", {})
    data = alias_answer(probe, packet)
    data["records"][0]["text"] = "差额8万元待核。"
    with pytest.raises(probe.protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
        probe.parse(packet, reply(data))
    packet["context"]["sources"][2]["version"] = "v2"
    with pytest.raises(probe.Refused, match="SAMPLE_MISMATCH"):
        probe.parse(packet, reply(data))


def test_all_reference_orders(probe):
    packet, _ = probe.build("preread", {})
    valid = {
        s["alias"]: ref(s)
        for s in packet["context"]["sources"]
        if s["kind"] != "element"
    }
    count = 0
    for length in range(5):
        for order in permutations(valid, length):
            data = alias_answer(probe, packet)
            row = data["records"][0].copy()
            data["records"].append(row)
            row["refs"] = list(order)
            row["text"] = "材料对应关系待核。"
            assert probe.parse(packet, reply(data))[1]["refs"] == [
                valid[k] for k in order
            ]
            count += 1
    assert count == 65


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (None, "REF_LIST_REQUIRED"),
        (["E01", 1], "REF_STRING_REQUIRED"),
        (["M01"], "REF_ELEMENT"),
        (["synthetic-extra-source"], "REF_UNKNOWN"),
        ([{"alias": "E01", "quote": "unsafe"}], "REF_STRING_REQUIRED"),
    ],
)
def test_ref_diagnostic_no_payload(probe, batch, bad, reason):
    seen = []
    submit = mock_cloud(probe, seen)

    def malformed(*args, **kwargs):
        raw = submit(*args, **kwargs)
        message = raw["choices"][0]["message"]
        obj = json.loads(message["content"])
        obj["records"][0]["refs"] = bad
        message["content"] = json.dumps(obj)
        return raw

    batch["submit"] = malformed
    with pytest.raises(probe.Refused, match="STOP_NO_RETRY"):
        probe.simulate_batch(**batch)
    log = batch["ledger"].read_text()
    assert len(seen) == 1 and "synthetic-extra-source" not in log
    assert json.loads(log.splitlines()[-1])["reason"] == reason
    with pytest.raises(FileExistsError):
        probe.simulate_batch(**batch)
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("stage", "phases", "prior"),
    [
        ("draft", ["draft"], [0]),
        ("challenge", ["challenge"], [1]),
        ("neutral", ["preread", "review"], [0, 4]),
        ("debate", ["draft", "challenge", "response"], [0, 1, 2]),
        (
            "full",
            ["preread", "draft", "challenge", "response", "review"],
            [0, 0, 1, 2, 4],
        ),
    ],
)
def test_independent_stage(probe, stage, phases, prior, monkeypatch):
    import socket

    def denied(*args, **kwargs):
        pytest.fail(
            "offline stage tried a file write, network call, or credential lookup"
        )

    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(probe, "simulate_batch", denied)
    monkeypatch.setattr(probe.providers, "dotenv_values", denied)
    assert not probe.cli([])["live_enabled"]
    result = probe.cli(["--offline", stage])
    assert result["passed"] and result["simulated"] and not result["live_enabled"]
    assert result["paid_calls"] == 0 and Decimal(result["cost_cny"]) == 0
    (report,) = result["stages"]
    assert report["passed"] and report["simulated"]
    assert [step["phase"] for step in report["steps"]] == phases
    assert [step["prior_records"] for step in report["steps"]] == prior
    for step in report["steps"]:
        assert step["records"] == (7 if step["phase"] == "review" else 1)
        assert step["state"] == "validated" and not step["fixes"]
    assert "借条" not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize(
    ("case", "code"),
    [("bad-ref", "REF_UNKNOWN"), ("wrong-amount", "UNSUPPORTED_CLAIM")],
)
def test_all_scopes_stop_on_first_bad_result(probe, case, code):
    result = probe.cli(["--offline", "all", "--case", case])
    assert not result["passed"] and len(result["stages"]) == 5
    for report in result["stages"]:
        (only,) = report["steps"]
        assert (
            only["state"] == "rejected"
            and only["reason"] == code
            and only["index"] == 0
        )
    assert "E99" not in json.dumps(result)


def test_offline_repair(probe):
    result = probe.cli(["--offline", "full", "--case", "repair"])
    assert result["passed"]
    steps = result["stages"][0]["steps"]
    assert steps[0]["fixes"] == ["FENCE", "REF_DEDUP"]
    assert all(not s["fixes"] for s in steps[1:])


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("one-sided", "GAP_EVIDENCE"),
        ("law-only", "GAP_EVIDENCE"),
        ("duplicate", "GAP_REPEATED"),
        ("omitted", "GAP_MISSING"),
    ],
)
def test_offline_preread_faults_only_report_stages_that_ran(probe, case, reason):
    report = probe.cli(["--offline", "all", "--case", case])
    assert not report["passed"] and report["paid_calls"] == 0
    assert [s["stage"] for s in report["stages"]] == ["neutral", "full"]
    for stage in report["stages"]:
        (step,) = stage["steps"]
        assert step["phase"] == "preread" and step["state"] == "rejected"
        assert (step["rule"] or step["reason"]) == reason
    with pytest.raises(SystemExit) as invalid:
        probe.cli(["--offline", "draft", "--case", case])
    assert invalid.value.code == 2


@pytest.mark.parametrize(
    "statement",
    [
        "两份材料相差7万元，需进一步查明。",
        "借条64万元与回单57万元相差7万元，尚需进一步核实。",
        "7万元的差额有待查证。",
        "应当进一步核对该差额7万元。",
        "仅凭借条难以证明足额交付。",
        "现有材料不足以认定借款人实际收到64万元。",
        "差额7万元是否已支付，仍待核实。",
        "无法认定差额7万元已支付，仍待核。",
        "对方可能以交付不足为由提出抗辩。",
        "实际交付情况未明。",
        "应当调取实际交付凭证。",
        "两份凭据相差7万元（待核）。",
        "两份凭据差额为70000元，该差额是否实际交付待核。",
        "7万元的差额尚待核，单凭现有凭据不足以证明请求方主张的64万元已足额交付。",
        "不足以证明请求方主张的64万元已足额交付。",
        "原告对本金全额支付承担举证责任。",
        "请求方就借款足额交付承担举证责任。",
        "借款人应就该笔款项是否实际交付负有举证责任。",
        "核对原件后，方可认定实际交付金额。",
    ],
)
def test_scoped_qualifiers_preserve_opinion(probe, statement):
    packet, _ = probe.build("draft", {})
    data = json.loads(probe.simulated_content("draft", "clean"))
    data["records"][0]["text"] = statement
    rows, fixes = probe.decode(packet, json.dumps(data))
    assert rows[0]["text"] == statement and not fixes


@pytest.mark.parametrize(
    "statement",
    [
        "差额7万元待核。请补充足额交付的凭证。",
        "实际交付金额仍需核对。",
        "足额交付的事实尚待证明。",
        "关于实际交付的举证责任由请求方承担。",
        "借条上记载的数额不能直接推定为实际交付金额。",
        "请核实是否另以现金交付。",
        "请补充现金交付凭证。",
        "尚缺现金付款记录。",
        "缺少足额交付的证据。",
        "没有付款凭证。",
        "尚需查明是否另有现金支付。",
        "实际交付仍需核实。",
        "现有证据无法证明款项已全部到账。",
        "尚需核对实际交付情况。",
    ],
)
def test_verification_is_not_a_finding(probe, statement):
    packet, _ = probe.build("preread", {})
    data = json.loads(probe.simulated_content("preread", "clean"))
    if "差额" in statement:
        data["records"][0]["text"] = statement
    else:
        data["records"].append(data["records"][0] | {"text": statement})
    rows, fixes = probe.decode(packet, json.dumps(data))
    assert not fixes and rows[-1]["text"] == statement


@pytest.mark.parametrize(
    "statement",
    [
        "差额7万元待核，另以现金交付。",
        "差额7万元待核。剩余款项未交付。",
        "差额7万元待核，确认未付款。",
        "款项已全部到账。",
        "剩余部分已结清。",
        "借款人没有付款。",
        "没有付款凭证，所以没有付款。",
        "没有付款凭证，但确已现金交付。",
        "另行现金支付。",
        "已通过现金交付。",
        "请补充足额交付的凭证，但实际已付款。",
        "请补充已足额交付的凭证。",
        "并非足额交付的事实尚待证明。",
        "实际交付金额仍需核对，款项已全部到账。",
        "关于实际交付的举证责任由请求方承担，且确已交付。",
        "无法证明足额交付，但差额已用现金支付。",
        "请核对是否足额交付，差额未支付。",
    ],
)
def test_pending_cannot_cover_another_positive_or_negative_claim(probe, statement):
    packet, _ = probe.build("draft", {})
    data = json.loads(probe.simulated_content("draft", "clean"))
    data["records"][0]["alternative"] = statement
    with pytest.raises(probe.protocol.ProtocolError) as error:
        probe.decode(packet, json.dumps(data))
    assert error.value.field == "alternative"
    assert error.value.rule in {"PERFORMANCE", "GAP_PERFORMANCE"}


@pytest.mark.parametrize(
    "statement",
    [
        "借款人实际收到64万元，签名待核。",
        "签名尚待核实，借款人已收到64万元。",
        "不能证明足额交付，但借款人已收到64万元。",
        "并非难以证明足额交付。",
        "差额7万元无需进一步查明。",
        "差额7万元已支付，仍待核实。",
        "差额7万元尚待核实，但已足额交付。",
        "差额7万元（待核），但已足额交付。",
        "差额7万元（无需核实）。",
        "差额7万元，是否实际交付无需核实。",
        "差额8万元（待核）。",
        "不足以证明请求方主张的64万元已足额交付，但实际收到64万元。",
        "请求方主张的64万元已足额交付。",
        "差额7万元尚待核。两份材料相差7万元，足额交付仍需补证。",
        "若另有收据，或可解释为差额7万元另行以现金交付。",
        "原告对借款足额交付承担举证责任，且已足额交付。",
        "请求方就借款已足额交付承担举证责任。",
        "申请人已付款，才能确认实际支付金额。",
        "方可认定实际交付金额为64万元。",
        "差额8万元，需进一步查明。",
        "差额7万元；签名待核。",
        "差额7万元，需进一步查明。被告已承认收款。",
        "难以证明足额交付，依据《虚构规则》第九条。",
    ],
)
def test_unrelated_qualifier_never_excuses_claim(probe, statement):
    packet, _ = probe.build("draft", {})
    data = json.loads(probe.simulated_content("draft", "clean"))
    data["records"][0]["condition"] = statement
    with pytest.raises(probe.protocol.ProtocolError) as error:
        probe.decode(packet, json.dumps(data))
    assert error.value.code == "UNSUPPORTED_CLAIM"
    assert error.value.field == "condition"


def test_qualifier_cannot_authorize_attribution_or_replace_evidence(probe):
    for phase, field, value, expected in (
        ("draft", "text", "现有材料不足以证明原告主张的64万元已足额交付。", "SPEAKER"),
        ("challenge", "impact", "差额7万元仍待核实。", "GAP_EVIDENCE"),
    ):
        packet, _ = probe.build(phase, probe.initial_records([phase]))
        data = json.loads(probe.simulated_content(phase, "clean"))
        row = data["records"][0]
        row[field] = value
        if phase == "challenge":
            row["refs"] = ["L01"]
            row["text"] = "依据是否充分？"
        with pytest.raises(probe.protocol.ProtocolError) as error:
            probe.decode(packet, json.dumps(data))
        assert (error.value.field, error.value.rule) == (field, expected)


@pytest.mark.parametrize(
    ("statement", "accepted"),
    [
        ("借条金额不等同于实际交付金额。", True),
        ("借据所载金额不能直接等同于实际交付的数额。", True),
        ("合同约定的金额并不代表实际支付金额。", True),
        ("借条金额等于实际交付金额。", False),
        ("并非借条金额不等同于实际交付金额。", False),
        ("借条金额不等同于实际交付金额，但借款人已收到64万元。", False),
        ("借条金额不等同于实际交付金额，实际交付金额为64万元。", False),
        ("借条金额不等同于实际交付金额。差额8万元待核。", False),
    ],
)
def test_preread_distinguishes_amount_comparison_from_payment(
    probe, statement, accepted
):
    packet, _ = probe.build("preread", {})
    body = json.loads(probe.simulated_content("preread", "clean"))
    body["records"].append(body["records"][0] | {"text": statement})
    if accepted:
        rows, fixes = probe.decode(packet, json.dumps(body))
        assert rows[1]["text"] == statement and not fixes
    else:
        with pytest.raises(probe.protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
            probe.decode(packet, json.dumps(body))


def test_review_language_does_not_hide_invalid_later_record(probe):
    packet, _ = probe.build("preread", {})
    data = json.loads(probe.simulated_content("preread", "clean"))
    data["records"][0]["text"] = "借款人可能已收到64万元。"
    with pytest.raises(probe.protocol.ProtocolError) as error:
        probe.decode(packet, json.dumps(data))
    assert error.value.code == "REVIEW_LANGUAGE" and error.value.index == 0
    data["records"].append(data["records"][0] | {"text": "差额8万元待核。"})
    with pytest.raises(probe.protocol.ProtocolError) as error:
        probe.decode(packet, json.dumps(data))
    assert error.value.code == "UNSUPPORTED_CLAIM" and error.value.index == 1


@pytest.mark.parametrize("case", ["qualified", "gap-request", "dedicated"])
def test_offline_qualified_all_roles(probe, case):
    result = probe.cli(["--offline", "all", "--case", case])
    assert result["passed"] and not result["paid_calls"]
    assert len(result["stages"][-1]["steps"]) == 5
    assert all(
        not step["fixes"] for stage in result["stages"] for step in stage["steps"]
    )


@pytest.mark.parametrize(
    "text",
    ["差额7万元，需核实签名。", "差额7万元，签名待核。", "借款人可能已收到64万元。"],
)
def test_ambiguous_stops_before_next_role(probe, text):
    packet, _ = probe.build("draft", {})
    data = json.loads(probe.simulated_content("draft", "clean"))
    data["records"][0]["gap"] = text
    with pytest.raises(probe.protocol.ProtocolError) as error:
        probe.decode(packet, json.dumps(data))
    assert error.value.code == "REVIEW_LANGUAGE" and error.value.field == "gap"


@pytest.mark.parametrize(
    ("case", "state", "reason"),
    [
        ("wrong-link", "needs_review", "REVIEW_LINK"),
        ("uncertain", "needs_review", "REVIEW_LANGUAGE"),
        ("fake-law", "rejected", "UNSUPPORTED_CLAIM"),
    ],
)
def test_review_or_rejection_stops_stage(probe, case, state, reason):
    result = probe.cli(["--offline", "full", "--case", case])
    assert not result["passed"]
    (step,) = result["stages"][0]["steps"]
    assert step["state"] == state and step["reason"] == reason
    assert "不存在的模拟规则" not in json.dumps(result, ensure_ascii=False)


def test_no_fallback_and_no_cascading_failures(probe, monkeypatch):
    original = probe.simulated_content

    def broken_draft(phase, case):
        return original(phase, "bad-ref" if phase == "draft" else case)

    monkeypatch.setattr(probe, "simulated_content", broken_draft)
    stages = {r["stage"]: r for r in probe.cli(["--offline", "all"])["stages"]}
    assert stages["challenge"]["passed"] and stages["neutral"]["passed"]
    for stage in ("draft", "debate", "full"):
        assert not stages[stage]["passed"]
        assert stages[stage]["steps"][-1]["phase"] == "draft"


@pytest.mark.parametrize(
    "args",
    [
        ["--once-ar13-20261223-v2"],
        ["--offline", "./possible-file"],
        ["--offline", "full", "--case", "https://example.invalid"],
        ["--offline", "full", "--request", "payload"],
        ["--offline", "all", "--case", "clean", "extra"],
    ],
)
def test_fixed_options_only(probe, args):
    with pytest.raises(SystemExit) as info:
        probe.cli(args)
    assert info.value.code == 2
