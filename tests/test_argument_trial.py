"""阶段隔离、用量边界和不可重启。仅注入离线回执。"""

import importlib
import json
from decimal import Decimal
from pathlib import Path

import pytest


@pytest.fixture
def trial(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/model-gateway")
    )
    t = importlib.import_module("argument_trial")
    p = t.probe
    monkeypatch.setattr(p, "check_day", lambda: None)
    monkeypatch.setattr(
        t.providers, "resolve", lambda *a: pytest.fail("credential lookup")
    )
    configs = {
        cap: t.providers.Config(
            t.providers.BASES[p.ROUTES[cap].vendor][0], "offline-only"
        )
        for cap in p.RATES
    }
    return t, {"configs": configs, "ledger": tmp_path / "trial.jsonl"}


def transport(t, seen, fault=None):
    def submit(url, *, deadline, key, body):
        assert key == "offline-only"
        obj = json.loads(body)
        prompt, user = obj["messages"]
        ctx = json.loads(user["content"])
        phase = next(
            k for k, v in t.probe.roles.TASKS.items() if prompt["content"].startswith(v)
        )
        assert obj["model"] == t.probe.ROUTES[t.probe.STEPS[phase]].model
        seen.append((phase, [p["key"] for p in ctx["parts"]]))
        if fault == "timeout":
            raise TimeoutError
        data = json.loads(t.probe.simulated_content(phase, "clean"))
        if fault == "reference" and len(seen) == 1:
            data["records"][0]["refs"] = ["private-phrase"]
        if fault == "grounding" and phase in ("draft", "challenge", "review"):
            field, statement = {
                "draft": ("condition", "差额8万元待核。"),
                "challenge": ("impact", "对方已承认欠款。"),
                "review": ("reason", "交易号TX999。"),
            }[phase]
            data["records"][0][field] = "private-phrase" + statement
        if fault == "review" and phase == "review":
            for row in data["records"]:
                if row["dimension"] == "law":
                    row.update(status="pass", route="none")
        if fault == "debate" and phase == "response":
            data["records"] = []
        result = {"role": "assistant", "content": json.dumps(data)}
        return {
            "model": obj["model"],
            "id": "synthetic-id",
            "choices": [{"finish_reason": "stop", "message": result}],
            "usage": {"prompt_tokens": 1024, "completion_tokens": 200},
        }

    return submit


@pytest.mark.parametrize(
    ("scope", "limit", "total"),
    [("roles", 4, "1.630208"), ("all", 12, "3.702784"), ("all-v3", 12, "3.702784")],
)
def test_limits_and_order(trial, scope, limit, total):
    t, params = trial
    seen = []
    assert t.run_stages(scope, **params, submit=transport(t, seen))
    assert len(seen) == limit
    expected = [
        ("draft", []),
        ("challenge", ["P01"]),
        ("preread", []),
        ("review", ["I01", "P01", "A01", "R01"]),
    ]
    if scope in ("all", "all-v3"):
        expected += (
            expected[:2]
            + [("response", ["P01", "A01"]), ("preread", [])]
            + expected[:2]
            + [("response", ["P01", "A01"]), expected[3]]
        )
    assert seen == expected
    log = params["ledger"].read_text()
    assert all(
        s not in log for s in ("synthetic-id", "offline-only", "content", "quote")
    )
    events = [json.loads(line) for line in log.splitlines()]
    assert events[0]["upper_cny"] == total and events[-1]["state"] == "complete"
    if scope == "all-v3":
        assert events[0]["batch"] == t.SIXTH
        assert events[0]["cap_cny"] == "4"
        assert t.SIXTH_LOCK not in (t.LOCK, t.FOURTH_LOCK, t.FIFTH_LOCK)
    assert events[-1]["sent"] == limit
    billed = [e for e in events if e["state"] == "metered"]
    assert len(billed) == limit
    assert sum(Decimal(e["upper_cny"]) for e in billed) == Decimal(
        events[-1]["upper_cny"]
    )
    with pytest.raises(FileExistsError):
        t.run_stages("roles", **params, submit=transport(t, seen))
    assert len(seen) == limit


@pytest.mark.parametrize(
    ("fault", "calls"), [("reference", 4), ("review", 4), ("debate", 7)]
)
@pytest.mark.parametrize("scope", ["all", "all-v3"])
def test_stops_dependent_stages_only(trial, fault, calls, scope):
    t, params = trial
    seen = []
    assert not t.run_stages(scope, **params, submit=transport(t, seen, fault))
    assert len(seen) == calls
    log = params["ledger"].read_text()
    assert "private-phrase" not in log
    events = [json.loads(line) for line in log.splitlines()]
    assert events[-1]["state"] == "partial" and events[-2]["state"] == "skipped"
    if fault == "reference":
        assert events[-1]["passed"]["neutral"]
        rejected = next(e for e in events if e["state"] == "rejected")
        assert (
            rejected["reason"] == "REF_UNKNOWN"
            and rejected["field"] == "refs"
            and rejected["index"] == 0
        )
    if fault == "review":
        assert any(e["state"] == "sample_failed" for e in events)


def test_uncertain_cost_stops_all(trial):
    t, params = trial
    seen = []
    with pytest.raises(t.Refused, match="STOP_NO_RETRY"):
        t.run_stages("all", **params, submit=transport(t, seen, "timeout"))
    assert len(seen) == 1
    assert (
        json.loads(params["ledger"].read_text().splitlines()[-1])["state"] == "pending"
    )


def test_grounding_failure_logs_only_rule_and_field(trial, capsys):
    t, params = trial
    seen = []
    assert not t.run_stages("all", **params, submit=transport(t, seen, "grounding"))
    log = params["ledger"].read_text()
    output = capsys.readouterr().out
    assert output == log and "private-phrase" not in log and "TX999" not in log
    events = [json.loads(line) for line in log.splitlines()]
    failed = [e for e in events if e["state"] == "rejected"]
    assert [(e["phase"], e["field"], e["rule"]) for e in failed] == [
        ("draft", "condition", "AMOUNT"),
        ("challenge", "impact", "SPEAKER"),
        ("review", "reason", "SERIAL"),
    ]
    assert all(e["index"] == 0 and e["reason"] == "UNSUPPORTED_CLAIM" for e in failed)
    assert len(seen) == 4 and events[-1]["state"] == "partial"


@pytest.mark.parametrize(
    ("statement", "rule"),
    [
        ("差额7万元。", "GAP_QUALIFIER"),
        ("差额7万元待核但已交付。", "GAP_PERFORMANCE"),
        ("差额64万元待核。", "GAP_EVIDENCE"),
        ("“未知原文”", "QUOTE"),
        ('"未知原文"', "QUOTE"),
        ("《虚构条例》第三条", "LITERAL"),
        ("已足额交付。", "PERFORMANCE"),
        ("E98需核对。", "SOURCE"),
        ("E01.9需核对。", "SENTENCE"),
    ],
)
def test_specific_grounding_rules(trial, statement, rule):
    t, _ = trial
    packet, _ = t.probe.build("draft", {})
    body = json.loads(t.probe.simulated_content("draft", "clean"))
    body["records"][0]["alternative"] = statement
    with pytest.raises(t.probe.protocol.ProtocolError) as err:
        t.probe.decode(packet, json.dumps(body))
    assert err.value.code == "UNSUPPORTED_CLAIM"
    assert err.value.field == "alternative" and err.value.rule == rule
    assert statement not in err.value.reason()


@pytest.mark.parametrize(
    ("fault", "sent", "passed"),
    [
        (None, 5, True),
        ("grounding", 2, False),
        ("debate", 4, False),
        ("review", 5, False),
    ],
)
@pytest.mark.parametrize("scope", ["full", "full-v3", "full-v4", "full-v5"])
def test_full_batch_end_to_end(trial, fault, sent, passed, scope):
    t, params = trial
    seen = []
    assert t.run_stages(scope, **params, submit=transport(t, seen, fault)) is passed
    events = [json.loads(line) for line in params["ledger"].read_text().splitlines()]
    assert (
        events[0]["batch"]
        == {
            "full": t.FOURTH,
            "full-v3": t.FIFTH,
            "full-v4": t.SEVENTH,
            "full-v5": t.EIGHTH,
        }[scope]
    )
    assert (
        len(
            {
                t.LOCK,
                t.FOURTH_LOCK,
                t.FIFTH_LOCK,
                t.SIXTH_LOCK,
                t.SEVENTH_LOCK,
                t.EIGHTH_LOCK,
            }
        )
        == 6
    )
    assert events[0]["upper_cny"] == "1.740800" and events[0]["cap_cny"] == "2"
    assert events[1]["fixed_prior"] == []
    assert events[-1]["sent"] == sent and events[-1]["passed"] == {"full": passed}
    assert (
        seen
        == [
            ("preread", []),
            ("draft", []),
            ("challenge", ["P01"]),
            ("response", ["P01", "A01"]),
            ("review", ["I01", "P01", "A01", "R01"]),
        ][:sent]
    )
    with pytest.raises(FileExistsError):
        t.run_stages(scope, **params, submit=transport(t, seen))
    assert len(seen) == sent


@pytest.mark.parametrize("scope", ["full", "full-v3", "all-v3", "full-v4", "full-v5"])
def test_full_batch_rejects_alternate_ledger(trial, scope):
    t, params = trial
    seen = []
    with pytest.raises(t.Refused, match="PLAN_MISMATCH"):
        t.run_stages(scope, **params, submit=transport(t, seen), simulated=False)
    assert not seen and not params["ledger"].exists()


@pytest.mark.parametrize("scope", ["full-v3", "all-v3", "full-v4", "full-v5"])
def test_latest_batches_reject_old_prompt(trial, monkeypatch, scope):
    t, params = trial
    seen = []
    monkeypatch.setitem(t.probe.roles.VERSIONS, "preread", "C20.preread.4")
    with pytest.raises(t.Refused, match="PLAN_MISMATCH"):
        t.run_stages(scope, **params, submit=transport(t, seen))
    assert not seen and not params["ledger"].exists()


def test_latest_batch_does_not_accept_other_fifth_version_roles(trial, monkeypatch):
    t, params = trial
    seen = []
    monkeypatch.setitem(t.probe.roles.VERSIONS, "preread", "C20.review.5")
    with pytest.raises(t.Refused, match="PLAN_MISMATCH"):
        t.run_stages("full-v5", **params, submit=transport(t, seen))
    assert not seen and not params["ledger"].exists()


@pytest.mark.parametrize(
    ("case", "reason", "rule", "index"),
    [
        ("omitted", "GAP_MISSING", "", None),
        ("one-sided", "UNSUPPORTED_CLAIM", "GAP_EVIDENCE", 1),
        ("law-only", "UNSUPPORTED_CLAIM", "GAP_EVIDENCE", 2),
        ("duplicate", "GAP_REPEATED", "", 3),
    ],
)
def test_v5_bad_difference_stops_before_draft(trial, case, reason, rule, index):
    t, params = trial
    seen = []
    good = transport(t, seen)

    def submit(*args, **kwargs):
        receipt = good(*args, **kwargs)
        message = receipt["choices"][0]["message"]
        message["content"] = t.probe.simulated_content("preread", case)
        return receipt

    assert not t.run_stages("full-v5", **params, submit=submit)
    assert seen == [("preread", [])]
    events = [json.loads(line) for line in params["ledger"].read_text().splitlines()]
    problem = events[-3]
    assert problem["state"] == "rejected" and events[-2]["state"] == "stage_failed"
    assert (problem["reason"], problem["rule"], problem["index"]) == (
        reason,
        rule,
        index,
    )
    assert not any(e["state"] == "validated" for e in events)
    assert events[-1]["sent"] == 1 and events[-1]["state"] == "partial"
    assert sum(e["state"] == "metered" for e in events) == 1


def test_dedicated_comparison_survives_to_review_once(trial):
    t, params = trial
    seen = []
    good = transport(t, seen)

    def submit(*args, **kwargs):
        receipt = good(*args, **kwargs)
        phase, _ = seen[-1]
        receipt["choices"][0]["message"]["content"] = t.probe.simulated_content(
            phase, "dedicated"
        )
        return receipt

    assert t.run_stages("full-v5", **params, submit=submit)
    assert seen == [
        ("preread", []),
        ("draft", []),
        ("challenge", ["P01"]),
        ("response", ["P01", "A01"]),
        ("review", ["I01", "I02", "I03", "P01", "A01", "R01"]),
    ]
    events = [json.loads(line) for line in params["ledger"].read_text().splitlines()]
    findings = [e["findings"] for e in events if e["state"] == "validated"]
    assert [len(group) for group in findings] == [3, 1, 1, 1, 7]
    assert [row["key"] for group in findings for row in group if row["gap_7"]] == [
        "I01"
    ]
    assert findings[0][0]["refs"] == ["E01", "E02"]
    assert sum(e["state"] == "metered" for e in events) == 5
    assert events[-1]["state"] == "complete"


@pytest.mark.parametrize("scope", ["full", "full-v3", "full-v4"])
def test_closed_batch_never_sends_even_if_ledger_missing(trial, monkeypatch, scope):
    t, params = trial
    seen = []
    batch, _ = t.FULL_BATCHES[scope]
    monkeypatch.setitem(t.FULL_BATCHES, scope, (batch, params["ledger"]))
    with pytest.raises(t.Refused, match="PLAN_MISMATCH"):
        t.run_stages(scope, **params, submit=transport(t, seen), simulated=False)
    assert not seen and not params["ledger"].exists()


def test_budget_before_send(trial, monkeypatch):
    t, params = trial
    monkeypatch.setitem(t.SCOPES, "all", (tuple(t.probe.STAGES), 12, Decimal(3)))
    seen = []
    with pytest.raises(t.Refused, match="PLAN_MISMATCH"):
        t.run_stages("all", **params, submit=transport(t, seen))
    assert not seen and not params["ledger"].exists()


@pytest.mark.parametrize("fault", ["timeout", "expired"])
def test_stop_after_metered_stages(trial, monkeypatch, fault):
    """三次已计量，第四次分别在发送之前和发送之后停止。"""
    t, params = trial
    seen = []
    good = transport(t, seen)

    def check_day():
        if fault == "expired" and len(seen) >= 3:
            raise t.Refused("PERMIT_EXPIRED")

    def submit(*args, **kwargs):
        if len(seen) == 3:
            return transport(t, seen, "timeout")(*args, **kwargs)
        return good(*args, **kwargs)

    monkeypatch.setattr(t.probe, "check_day", check_day)
    expired = fault == "expired"
    with pytest.raises(
        t.Refused, match="PERMIT_EXPIRED" if expired else "STOP_NO_RETRY"
    ):
        t.run_stages("all", **params, submit=submit)
    before = params["ledger"].read_bytes()
    events = [json.loads(line) for line in before.splitlines()]
    sent = [e["call_id"] for e in events if e["state"] == "sending"]
    billed = [e["call_id"] for e in events if e["state"] == "metered"]
    assert len(seen) == len(sent) == (3 if expired else 4)
    assert len(set(sent)) == len(sent) and billed == sent[:3]
    last = events[-1]
    assert last["call_id"] == sent[-1]
    if expired:
        assert last["state"] == "validated" and last["phase"] == "preread"
    else:
        assert last["state"] == "pending" and last["phase"] == "review"
        assert last["reason"] == "timeout"
    monkeypatch.setattr(t.probe, "check_day", lambda: None)
    with pytest.raises(FileExistsError):
        t.run_stages("all", **params, submit=good)
    assert len(seen) == len(sent) and params["ledger"].read_bytes() == before


def test_final_review_is_scored_independently(trial):
    """独立审查通过，也不能替代整轮最后一次审查。"""
    t, params = trial
    seen = []
    good = transport(t, seen)
    bad_review = transport(t, seen, "review")

    def submit(*args, **kwargs):
        return (bad_review if len(seen) == 11 else good)(*args, **kwargs)

    assert not t.run_stages("all", **params, submit=submit)
    events = [json.loads(line) for line in params["ledger"].read_text().splitlines()]
    failed, summary = events[-2:]
    assert failed["state"] == "sample_failed" and failed["group"] == "full"
    assert failed["signals"]["law_unresolved"] is False
    assert summary["state"] == "partial" and summary["sent"] == len(seen) == 12
    assert summary["passed"] == {k: k != "full" for k in t.probe.STAGES}
    billed = [Decimal(e["upper_cny"]) for e in events if e["state"] == "metered"]
    assert len(billed) == 12 and sum(billed) == Decimal(summary["upper_cny"])
