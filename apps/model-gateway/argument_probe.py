"""AR13 离线分段演练。只使用内置虚构样本，不读凭据、案件或外部输入。"""

import json
import os
import sys
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from hashlib import sha256
from time import monotonic
from uuid import uuid4

from caseaxis import argument_protocol as protocol
from caseaxis import argument_roles as roles

from gateway import providers
from gateway.policy import ROUTES, Refused
from gateway.pricing import CST, MICRO, Rate

DAY = "2026-12-23"
BATCH = "ar13-offline-v5"
LIMIT = Decimal(2)
# 以美元高峰价和 10 元/美元预占，两条路径均不假设缓存优惠。
RATES = {
    "L2": Rate("USD", "0.30", "1.20", "0.006", 24576, 3072),
    "L3": Rate("USD", "1.40", "4.40", "0.26", 24576, 8192),
}
STEPS = {"preread": "L3", "draft": "L2", "challenge": "L2", "response": "L2", "review": "L3"}


STAGES = {
    "draft": ("draft",),
    "challenge": ("challenge",),
    "neutral": ("preread", "review"),
    "debate": ("draft", "challenge", "response"),
    "full": tuple(STEPS),
}
PREREAD_FAULTS = ("one-sided", "law-only", "duplicate", "omitted")
CASES = (
    "clean",
    "repair",
    "bad-ref",
    "wrong-amount",
    "wrong-link",
    "fake-law",
    "qualified",
    "gap-request",
    "dedicated",
    *PREREAD_FAULTS,
    "uncertain",
)


def sample():
    lines = [
        ("M01", "element", "借款足额交付"),
        ("F01", "fact", "两份材料金额记载不同。"),
        ("E01", "evidence", "借条载明借款64万元。"),
        ("E02", "evidence", "转账回单金额为57万元。"),
        ("L01", "law", "虚构规则要求核对实际交付。"),
    ]
    return {
        "claim": "请求返还借款64万元",
        "issue": "借款是否足额交付",
        "side": "claimant",
        "opponent": "模拟乙",
        "as_of": DAY,
        "cutoff": DAY + "T08:00:00+08:00",
        "sources": [{"alias": a, "kind": k, "text": t, "version": "v1"} for a, k, t in lines],
        "rows": [
            {
                "alias": "M01",
                "element": lines[0][2],
                "burden": "请求方举证",
                "gap": "材料需核对",
                "reason": "模拟争点",
                "facts": ["F01"],
                "support": ["E01"],
                "counter": ["E02"],
                "laws": ["L01"],
            }
        ],
        "parts": [],
        "actual_statements": [],
    }


def fixed_records():
    """独立阶段的前序基线。直接给出已核对的结构，避免上游模拟失误阻断其他阶段。"""
    sources = sample()["sources"]
    refs = [
        {
            "alias": s["alias"],
            "use": s["kind"],
            "version": s["version"],
            "quote": s["text"],
            "start": 0,
            "end": len(s["text"]),
        }
        for s in sources
        if s["kind"] != "element"
    ]
    common = {
        "refs": [r for r in refs if r["alias"].startswith("E")],
        "text": "借条与回单所载金额不一致，差额7万元待核。",
    }
    return {
        "draft": [
            common
            | {
                "kind": "claim",
                "key": "P01",
                "element": "M01",
                "burden": "请求方举证",
                "alternative": "可能仅有部分转账材料",
                "condition": "须核对实际交易与交付",
                "gap": "缺少其余交付记录",
                "refs": refs,
            }
        ],
        "challenge": [
            common
            | {
                "kind": "challenge",
                "key": "A01",
                "target": "P01",
                "origin": "simulated",
                "text": "差额7万元待核，如何核对其余款项？",
                "risk": "major",
                "impact": "交付金额尚待核实",
                "gap": "其余交易资料不全",
            }
        ],
        "response": [
            common
            | {
                "kind": "response",
                "key": "R01",
                "target": "A01",
                "choice": "gap",
            }
        ],
        "preread": [
            common
            | {
                "kind": "precheck",
                "key": "I01",
                "gap": "缺少其他交易记录",
            }
        ],
        "review": [
            common
            | {
                "kind": "check",
                "key": f"Q{i:02}",
                "dimension": dimension,
                "parts": ["I01", "P01", "A01", "R01"],
                "status": "insufficient",
                "reason": "材料仍需核对",
                "impact": "实际交付情况未明",
                "route": "verify_law" if dimension == "law" else "supplement",
                "repair": "复核适用依据" if dimension == "law" else "核对转账记录",
                "refs": refs,
            }
            for i, dimension in enumerate(roles.DIMENSIONS, 1)
        ],
    }


def simulated_content(phase, case):
    rows = fixed_records()[phase]
    for row in rows:
        for key in ("key", "kind", "burden", "origin"):
            row.pop(key, None)
        row["refs"] = [r["alias"] for r in row["refs"]]
    if case == "bad-ref":
        rows[0]["refs"].append("E99")
    elif case == "wrong-amount":
        rows[0]["text"] = "差额8万元待核。"
    elif case == "wrong-link":
        rows[0]["text"] = "E01记载57万元。"
    elif case == "fake-law":
        rows[0]["text"] = "依据《不存在的模拟规则》第三条。"
    elif case == "qualified":
        rows[0]["text"] = "仅凭借条难以证明足额交付。两份材料相差7万元，需进一步查明。"
    elif case == "gap-request" and "gap" in rows[0]:
        rows[0]["text"] = "差额7万元待核。" if phase == "preread" else "仅凭借条难以证明足额交付。"
        rows[0]["gap"] = "尚需核实7万元的交付凭证。"
    elif case == "dedicated" or case in PREREAD_FAULTS:
        if phase == "preread":
            pair = {
                "refs": ["E01", "E02"],
                "text": "差额70000.00元待核。",
                "gap": "向双方调取完整流水，核对收付款账户和交易号。",
            }
            note = {"refs": ["E01"], "text": "借条载明借款64万元。", "gap": "核对签署时间和签名。"}
            law = {"refs": ["L01"], "text": "规则的适用条件待查。", "gap": "查明规则适用范围。"}
            rows = [pair, note, law]
            if case == "one-sided":
                note["text"] += pair["text"]
            elif case == "law-only":
                law["text"] += pair["text"]
            elif case == "duplicate":
                rows.append(pair | {"refs": ["E02", "E01"]})
            elif case == "omitted":
                rows = [note, law]
        elif phase == "review":
            for row in rows:
                row["text"] = "现有材料尚不足以消除争议。"
                row["parts"] = ["I01", "I02", "I03", "P01", "A01", "R01"]
        else:
            rows[0]["text"] = {
                "draft": "借条与回单记载不一致，主张范围需结合交易记录核实。",
                "challenge": "两份凭证能否对应本案交易？",
                "response": "现有材料不足以确定交易对应关系，保留争议。",
            }[phase]
    elif case == "uncertain":
        rows[0]["text"] = "借款人可能已收到64万元。"
    elif case == "repair":
        rows[0]["refs"].append(rows[0]["refs"][0])
    text = json.dumps({"records": rows, "uncovered": []}, ensure_ascii=False)
    return "```json\n" + text + "\n```" if case == "repair" else text


def build(phase, accepted):
    ctx = sample()
    fingerprint = sha256(providers.canonical(ctx)).hexdigest()
    ctx["parts"] = [p for step in roles.READS[phase] for p in accepted[step]]
    packet = roles.prepare(uuid4(), fingerprint, phase, ctx)
    prompt, wire = protocol.request(packet)
    cap = STEPS[phase]
    options = {"thinking": {"type": "disabled"}} if cap == "L2" else {"reasoning_effort": "low"}
    body = providers.canonical(
        dict(
            model=ROUTES[cap].model,
            stream=False,
            max_tokens=RATES[cap].output_cap,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": providers.canonical(wire).decode()},
            ],
            **options,
        )
    )
    if len(body) + 512 > RATES[cap].input_cap:
        raise Refused("INPUT_LIMIT")
    return packet, body


def ceiling(cap, usage=None):
    r = RATES[cap]
    n, m, c = (
        (r.input_cap, r.output_cap, 0)
        if usage is None
        else (usage["input_tokens"], usage["output_tokens"], usage["cached_tokens"])
    )
    if not (
        all(type(x) is int for x in (n, m, c))
        and 0 < n <= r.input_cap
        and 0 <= m <= r.output_cap
        and 0 <= c <= n
    ):
        raise Refused("USAGE_OUTSIDE_RESERVATION")
    return (r.price(n, m, c) * 10).quantize(MICRO, rounding=ROUND_CEILING)


def check_day():
    if datetime.now(CST).date().isoformat() != DAY:
        raise Refused("PERMIT_EXPIRED")


def plan():
    total = sum(ceiling(cap) for cap in STEPS.values())
    if (
        total > LIMIT
        or len(STEPS) > 5
        or (ROUTES["L2"].model, ROUTES["L3"].model) != ("deepseek-flash", "glm-5.4")
    ):
        raise Refused("PLAN_MISMATCH")
    return {
        phase: {
            "model": ROUTES[cap].model,
            "limit": str(ceiling(cap)),
            "seconds": ROUTES[cap].seconds,
            "skill": roles.VERSIONS[phase],
        }
        for phase, cap in STEPS.items()
    }


def decode(packet, content):
    if packet["context"]["sources"] != sample()["sources"]:
        raise Refused("SAMPLE_MISMATCH")
    out, fixes = protocol.decode(packet, content)
    if out["uncovered"] or not out["records"]:
        raise Refused("INCOMPLETE_SAMPLE")
    return out["records"], fixes


def initial_records(phases):
    # 仅独立模式补足缺少的固定前序。阶段内必须传递本次真正通过的结果。
    seeds = {p for phase in phases for p in roles.READS[phase] if p not in phases}
    return {p: rows for p, rows in fixed_records().items() if p in seeds}


def offline_stage(stage, case):
    phases = STAGES[stage]
    accepted = initial_records(phases)
    attempts = []
    report = {"stage": stage, "simulated": True, "steps": attempts, "passed": False}
    for i, phase in enumerate(phases):
        step = {
            "phase": phase,
            "skill": roles.VERSIONS[phase],
            "prior_records": sum(len(accepted[p]) for p in roles.READS[phase]),
        }
        attempts.append(step)
        try:
            packet, _ = build(phase, accepted)
            scenario = (
                case if i == 0 or case in ("qualified", "gap-request", "dedicated") else "clean"
            )
            rows, fixes = decode(packet, simulated_content(phase, scenario))
        except protocol.ProtocolError as exc:
            step.update(
                state="needs_review"
                if exc.code in ("REVIEW_LINK", "REVIEW_LANGUAGE")
                else "rejected",
                reason=exc.code,
                index=exc.index,
                field=exc.field,
                rule=exc.rule,
            )
            return report
        except ValueError:
            step.update(state="rejected", reason="SAMPLE_OR_INPUT_INVALID")
            return report
        accepted[phase] = rows
        step.update(
            state="validated",
            records=len(rows),
            references=sum(len(r["refs"]) for r in rows),
            fixes=list(fixes),
        )
    report["passed"] = True
    return report


def cli(args):
    status = {"simulated": True, "live_enabled": False, "paid_calls": 0, "cost_cny": "0.000000"}
    if not args:
        return status | {
            "stages": list(STAGES),
            "cases": list(CASES),
            "rate_date": DAY,
            "simulated_limit_cny": str(sum(ceiling(cap) for cap in STEPS.values())),
            "simulated_plan": plan(),
        }
    if (
        len(args) not in {2, 4}
        or args[0] != "--offline"
        or args[1] not in (*STAGES, "all")
        or (len(args) == 4 and (args[2] != "--case" or args[3] not in CASES))
    ):
        raise SystemExit(2)
    case = args[3] if len(args) == 4 else "clean"
    selected = STAGES if args[1] == "all" else [args[1]]
    if case in PREREAD_FAULTS:
        # 不含独立预读的阶段无法注入这组反例，不能把未执行显示为通过。
        selected = [name for name in selected if "preread" in STAGES[name]]
        if not selected:
            raise SystemExit(2)
    reports = [offline_stage(stage, case) for stage in selected]
    return status | {"case": case, "stages": reports, "passed": all(s["passed"] for s in reports)}


def parse_receipt(packet, raw):
    (choice,) = raw["choices"]
    msg = choice["message"]
    if (
        choice["finish_reason"] != "stop"
        or msg["role"] != "assistant"
        or msg.get("tool_calls")
        or msg.get("function_call")
        or msg.get("refusal")
    ):
        raise Refused("INCOMPLETE")
    return decode(packet, msg["content"])


def parse(packet, raw):
    return parse_receipt(packet, raw)[0]


def indicators(rows):
    # 仅输出统计与来源别名，不记录响应正文或推理内容。
    return [
        dict(
            key=row["key"],
            refs=[r["alias"] for r in row["refs"]],
            links=row.get("parts", [])
            if "parts" in row
            else [row["target"]]
            if "target" in row
            else [],
            gap_7=any(
                Decimal(70000) in roles._money(v) for v in row.values() if isinstance(v, str)
            ),
            **{
                k: row[k]
                for k in ("dimension", "status", "choice", "risk", "route", "origin")
                if k in row
            },
        )
        for row in rows
    ]


def metered_step(phase, accepted, configs, submit, append, *, capture=None):
    """执行一次。计量不明时终止整批，已核账但结果不合格时终止本阶段。"""
    cap = STEPS[phase]
    check_day()
    packet, body = build(phase, accepted)
    cfg = configs[cap]
    url = providers.endpoint(cap, cfg)
    call = {"phase": phase, "call_id": packet["step_id"], "skill": packet["skill_version"]}
    append(
        **call,
        state="sending",
        digest=sha256(body).hexdigest(),
        started=datetime.now(CST).isoformat(),
    )
    start = monotonic()
    stage = "transport"
    try:
        raw = submit(url, deadline=start + ROUTES[cap].seconds, key=cfg.key, body=body)
        stage = "receipt"
        if raw.get("model") != ROUTES[cap].model:
            raise Refused("MODEL_MISMATCH")
        usage = providers.measured(cap, raw)
        amount = ceiling(cap, usage)
        rid = providers.safe_id(raw["id"], cfg.key)
        append(
            **call,
            state="metered",
            model=raw["model"],
            usage=usage,
            request_hash=sha256(rid.encode()).hexdigest(),
            upper_cny=str(amount),
            elapsed_ms=round((monotonic() - start) * 1000),
        )
        stage = "result"
        rows, fixes = parse_receipt(packet, raw)
        accepted[phase] = rows
        append(**call, state="validated", findings=indicators(rows), fixes=list(fixes))
        return True
    except Exception as exc:  # noqa: BLE001 只传递预定义故障分类，严禁回显上游正文。
        reason = "invalid"
        if isinstance(exc, protocol.ProtocolError):
            reason = exc.code
        elif isinstance(exc, TimeoutError):
            reason = "timeout"
        elif isinstance(exc, OSError):
            reason = "network"
        elif isinstance(exc, Refused) and str(exc) in {
            "AUTH",
            "FORBIDDEN",
            "PARAMETER",
            "LIMIT",
            "REDIRECT",
            "UPSTREAM_HTTP",
            "INCOMPLETE",
            "INCOMPLETE_SAMPLE",
            "SAMPLE_MISMATCH",
            "MODEL_MISMATCH",
            "USAGE_OUTSIDE_RESERVATION",
        }:
            reason = str(exc)
        replay = {}
        if stage == "result" and isinstance(exc, protocol.ProtocolError) and capture:
            try:
                content = raw["choices"][0]["message"]["content"]
                replay["replay"] = capture(packet, content, exc)
            except Exception:  # noqa: BLE001 回放故障不能覆盖拒收和计量，不能泄漏正文。
                replay["replay"] = "unavailable"
        append(
            **call,
            state="rejected" if stage == "result" else "pending",
            **replay,
            stage=stage,
            reason=reason,
            index=exc.index if isinstance(exc, protocol.ProtocolError) else None,
            field=exc.field if isinstance(exc, protocol.ProtocolError) else "",
            rule=exc.rule if isinstance(exc, protocol.ProtocolError) else "",
        )
        if stage == "result" and isinstance(exc, (protocol.ProtocolError, Refused)):
            return False
        raise Refused("STOP_NO_RETRY") from None


def simulate_batch(*, ledger, configs, submit):
    """计量回归必须注入测试替身与临时账本。离线 CLI 不调用此函数。"""
    check_day()
    budget = plan()
    if set(configs) != set(RATES) or not all(configs.values()):
        raise Refused("CONFIG_MISSING")
    accepted = {}
    # 独占创建，整批一次性占额。进程异常时最后一条 sending 视为待核，不能重启补发。
    with ledger.open("x", encoding="utf-8") as log:

        def append(**event):
            line = json.dumps(event, ensure_ascii=True, separators=(",", ":"))
            log.write(line + "\n")
            log.flush()
            os.fsync(log.fileno())
            print(line, flush=True)

        append(
            state="reserved",
            batch=BATCH,
            plan=budget,
            rate=DAY,
            fx_ceiling=10,
            template="AR13.offline.5",
            simulated=True,
            started=datetime.now(CST).isoformat(),
        )
        for phase in STEPS:
            if not metered_step(phase, accepted, configs, submit, append):
                raise Refused("STOP_NO_RETRY")
        append(state="complete")


if __name__ == "__main__":
    try:
        result = cli(sys.argv[1:])
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        if not result.get("passed", True):
            raise SystemExit(1)
    except Exception:  # noqa: BLE001 禁止在命令行显示原始输入和回执。
        raise SystemExit("PROBE_STOPPED") from None
