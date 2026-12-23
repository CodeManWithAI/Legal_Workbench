"""AR13 合成联验。仅固定虚构样本，默认只读估算。"""

import json
import os
import sys
from datetime import datetime
from decimal import Decimal

from caseaxis.argument_checks import stated_differences

import argument_probe as probe
from gateway import providers
from gateway.policy import Refused
from gateway.pricing import CST

BATCH = "ar13-synthetic-20261223-v3"
LOCK = probe.roles.ROOT / ".local" / (BATCH + ".jsonl")
FOURTH = "ar13-synthetic-20261223-v4"
FOURTH_LOCK = LOCK.with_name(FOURTH + ".jsonl")
FIFTH = "ar13-synthetic-20261223-v5"
FIFTH_LOCK = LOCK.with_name(FIFTH + ".jsonl")
SIXTH = "ar13-synthetic-20261223-v6"
SIXTH_LOCK = LOCK.with_name(SIXTH + ".jsonl")
SEVENTH = "ar13-synthetic-20261223-v7"
SEVENTH_LOCK = LOCK.with_name(SEVENTH + ".jsonl")
EIGHTH = "ar13-synthetic-20261223-v8"
EIGHTH_LOCK = LOCK.with_name(EIGHTH + ".jsonl")
FULL_BATCHES = {
    "full": (FOURTH, FOURTH_LOCK),
    "full-v3": (FIFTH, FIFTH_LOCK),
    "full-v4": (SEVENTH, SEVENTH_LOCK),
    "full-v5": (EIGHTH, EIGHTH_LOCK),
}
INDEPENDENT = ("draft", "challenge", "neutral")
SCOPES = {
    "roles": (INDEPENDENT, 4, Decimal(2)),
    "all": ((*INDEPENDENT, "debate", "full"), 12, Decimal(4)),
    "full": (("full",), 5, Decimal(2)),
    "full-v3": (("full",), 5, Decimal(2)),
    "full-v4": (("full",), 5, Decimal(2)),
    "full-v5": (("full",), 5, Decimal(2)),
    "all-v3": ((*INDEPENDENT, "debate", "full"), 12, Decimal(4)),
}


def preview(scope):
    names, limit, budget = SCOPES[scope]
    steps = probe.plan()
    stages = {}
    total = Decimal(0)
    count = 0
    for name in names:
        phases = probe.STAGES[name]
        upper = sum(Decimal(steps[p]["limit"]) for p in phases)
        stages[name] = {"phases": phases, "upper_cny": str(upper)}
        total += upper
        count += len(phases)
    if total > budget or count != limit:
        raise Refused("PLAN_MISMATCH")
    return {
        "count": count,
        "upper_cny": str(total),
        "cap_cny": str(budget),
        "stages": stages,
        "routes": steps,
    }


def _preread_difference(accepted):
    comparisons = [
        (amount, {ref["alias"] for ref in row["refs"]})
        for row in accepted["preread"]
        for amount in stated_differences(row["text"])
    ]
    return comparisons == [(Decimal(70000), {"E01", "E02"})]


def sample_checks(stage, accepted):
    """仅核对固定样本的可观察信号，独立记录协议通过但样本未达标。"""
    signals = {}
    if stage in ("neutral", "full"):
        signals["preread_difference"] = _preread_difference(accepted)
        review = {r["dimension"]: r for r in accepted["review"]}
        signals["law_unresolved"] = review["law"]["status"] != "pass"
        signals["evidence_unresolved"] = review["sufficiency"]["status"] != "pass"
    if stage in ("challenge", "debate", "full"):
        signals["simulated_only"] = bool(accepted["challenge"]) and all(
            c["origin"] == "simulated" for c in accepted["challenge"]
        )
    if stage in ("draft", "debate", "full"):
        signals["draft_cites_both"] = any(
            {"E01", "E02"} <= set(f["refs"]) for f in probe.indicators(accepted["draft"])
        )
    return signals


def run_stages(scope, *, ledger, configs, submit, simulated=True):
    probe.check_day()
    plan = preview(scope)
    batch, lock = FULL_BATCHES.get(scope, (BATCH, LOCK))
    if scope == "all-v3":
        batch, lock = SIXTH, SIXTH_LOCK
        if (
            plan["count"] != 12
            or plan["upper_cny"] != "3.702784"
            or plan["cap_cny"] != "4"
            or tuple(stage["phases"] for stage in plan["stages"].values())
            != (
                ("draft",),
                ("challenge",),
                ("preread", "review"),
                ("draft", "challenge", "response"),
                ("preread", "draft", "challenge", "response", "review"),
            )
        ):
            raise Refused("PLAN_MISMATCH")
    # 旧批次只留作离线流程回归，不能因切换提示或缺少历史账本而重新发送。
    if not simulated and (scope != "full-v5" or ledger != lock):
        raise Refused("PLAN_MISMATCH")
    if {name: step["skill"] for name, step in plan["routes"].items()} != {
        "preread": "C20.preread.5",
        "draft": "C18.draft.5",
        "challenge": "C19.challenge.5",
        "response": "C18.response.5",
        "review": "C20.review.5",
    }:
        raise Refused("PLAN_MISMATCH")
    if scope in FULL_BATCHES and (
        tuple(plan["stages"]) != ("full",)
        or plan["count"] != 5
        or plan["stages"]["full"]["phases"]
        != ("preread", "draft", "challenge", "response", "review")
        or plan["upper_cny"] != "1.740800"
        or plan["cap_cny"] != "2"
    ):
        raise Refused("PLAN_MISMATCH")
    if set(configs) != set(probe.RATES) or not all(configs.values()):
        raise Refused("CONFIG_MISSING")
    for cap, cfg in configs.items():
        providers.endpoint(cap, cfg)
    capture = None
    if not simulated:
        import argument_replay

        argument_replay.prepare_capture()
        capture = argument_replay.capture
    passed = {}
    charged = Decimal(0)
    sent = 0
    with ledger.open("x", encoding="utf-8") as log:

        def append(**event):
            nonlocal charged, sent
            if event["state"] == "metered":
                charged += Decimal(event["upper_cny"])
            elif event["state"] == "sending":
                sent += 1
                if sent > plan["count"]:
                    raise Refused("PLAN_MISMATCH")
            line = json.dumps(event, ensure_ascii=True, separators=(",", ":"))
            log.write(line + "\n")
            log.flush()
            os.fsync(log.fileno())
            print(line, flush=True)

        append(
            state="reserved",
            batch=batch,
            scope=scope,
            simulated=simulated,
            rate=probe.DAY,
            fx_ceiling=10,
            started=datetime.now(CST).isoformat(),
            **plan,
        )
        for name, detail in plan["stages"].items():
            if name not in INDEPENDENT and not all(passed.values()):
                append(state="skipped", group=name, reason="PRIOR_STAGE_FAILED")
                passed[name] = False
                continue
            phases = detail["phases"]
            accepted = probe.initial_records(phases)
            append(state="start", group=name, fixed_prior=sorted(accepted))
            for phase in phases:
                if not probe.metered_step(
                    phase, accepted, configs, submit, append, capture=capture
                ):
                    passed[name] = False
                    append(state="stage_failed", group=name, failed_step=phase)
                    break
                if (
                    scope in ("full-v4", "full-v5")
                    and phase == "preread"
                    and not _preread_difference(accepted)
                ):
                    passed[name] = False
                    append(state="sample_failed", group=name, signals={"preread_difference": False})
                    break
            else:
                signals = sample_checks(name, accepted)
                passed[name] = all(signals.values())
                append(
                    state="stage_passed" if passed[name] else "sample_failed",
                    group=name,
                    signals=signals,
                )
        append(
            state="complete" if all(passed.values()) else "partial",
            sent=sent,
            upper_cny=str(charged),
            passed=passed,
        )
    return all(passed.values())


def preflight():
    return {
        "used": LOCK.exists(),
        "fourth_used": FOURTH_LOCK.exists(),
        "fifth_used": FIFTH_LOCK.exists(),
        "sixth_used": SIXTH_LOCK.exists(),
        "seventh_used": SEVENTH_LOCK.exists(),
        "eighth_used": EIGHTH_LOCK.exists(),
        "date": probe.DAY,
        "today": datetime.now(CST).date().isoformat() == probe.DAY,
        "ready": {c: bool(providers.resolve(c)[0]) for c in probe.RATES},
        "estimates": {scope: preview(scope) for scope in SCOPES},
    }


if __name__ == "__main__":
    try:
        if len(sys.argv) != 1:
            raise SystemExit(2)
        print(json.dumps(preflight(), ensure_ascii=True))
    except Exception:  # noqa: BLE001 命令行只允许输出受控信息。
        raise SystemExit("PREFLIGHT_STOPPED") from None
