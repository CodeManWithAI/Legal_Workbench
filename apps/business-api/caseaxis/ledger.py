"""一条原话可用于多个命题。确认原话和确认命题相互独立。"""

import re
from collections import Counter
from datetime import datetime

from .library import browse, read_back, reference
from .operations import conflict, fields, string
from .organization import check, enum, ids, impact
from .protocol import Problem

SUPPORT = ["未评估", "有支持", "部分支持", "存在冲突", "证据不足", "有相反材料", "不适用"]
DIRECTIONS = ["正向", "反向", "待核"]
SOURCES = ["当事人陈述", "证人陈述", "文书", "交易", "沟通", "裁判记载", "其他"]


def option(b, k, n=300):
    return string(b[k], n) if b.get(k) else ""


def event_time(b, k):
    raw = option(b, k)
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        raise Problem(422, "BAD_REFERENCE") from None
    check(dt.tzinfo is not None)
    return dt


def links(op, prop, values, verified=False):
    rows = [op.find(v, "use", fresh=True) for v in ids(values)]
    for r in rows:
        check(r["prop"] == prop)
        if verified and r["state"] != "已核验":
            conflict()
        reference(op, r["ref"])
        op.allowed(r["items"])
    return rows


def focus(op, key):
    p = op.find(key, "proposition")
    op.allowed(p["items"])
    return p


def propose(op, key, b, *, origin=None):
    fields(
        b,
        ["question", "ref", "purpose", "direction"],
        [
            "speaker",
            "subject",
            "event",
            "from_at",
            "to_at",
            "recorded",
            "precision",
            "supersedes",
            "source_type",
            "start",
            "end",
            "lawyer",
        ],
    )
    rec, ref = reference(op, b["ref"])
    op.allowed(rec["items"])
    start, end, recorded = (event_time(b, k) for k in ("from_at", "to_at", "recorded"))
    check(not start or not end or start <= end)
    subj = option(b, "subject", 100)
    entity = op.insert("case_entity", display_name=subj) if subj else None
    precision = option(b, "precision", 30) or "未知"
    event = op.insert(
        "case_event",
        expression=option(b, "event"),
        from_at=start,
        to_at=end,
        recorded_at=recorded,
        precision_kind=precision,
    )
    previous = b.get("supersedes")
    if previous:
        focus(op, previous)
    payload = {
        "question": string(b["question"], 500),
        "subject": subj,
        "event": option(b, "event"),
        "from_at": option(b, "from_at"),
        "to_at": option(b, "to_at"),
        "recorded": option(b, "recorded"),
        "precision": precision,
        "identity": "候选",
        "supersedes": previous or "",
    }
    if origin:
        payload["origin"] = origin
    p = op.save(
        "proposition",
        "待核实",
        payload,
        rec["items"],
        subject_id=entity,
        event_id=event,
        supersedes_id=previous or None,
    )
    p["use"] = add_basis(op, p["id"], rec["items"], b, rec, ref)["id"]
    return p


def add_basis(op, prop, scope, b, rec, ref):
    text = ref["quote"]
    start, end = b.get("start", 0), b.get("end", len(text))
    check(type(start) is int and type(end) is int and 0 <= start < end <= len(text))
    quote = text[start:end]
    check(quote.strip())
    speaker = option(b, "speaker", 100)
    source = enum(b.get("source_type", "其他"), SOURCES)
    direction = enum(b["direction"], DIRECTIONS)
    mention = op.insert(
        "fact_mention",
        ref_id=ref["id"],
        unit_version_id=ref["unit_id"],
        quote=quote,
        speaker=speaker,
        start_at=start,
        end_at=end,
    )
    params = {
        "prop": prop,
        "entry": rec["id"],
        "ref": ref["id"],
        "quote": quote,
        "direction": direction,
        "speaker": speaker,
        "purpose": string(b["purpose"], 500),
        "source_type": source,
        "start": start,
        "end": end,
    }
    return op.save(
        "use",
        "已核验" if b.get("lawyer") is True else "待核实",
        params,
        scope + rec["items"],
        [rec["id"], ref["unit_id"]],
        prop_id=prop,
        ref_id=ref["id"],
        mention_id=mention,
    )


def use(op, key, b):
    p = focus(op, key)
    op.match(p["revision"])
    return update_use(op, key, b, p)


def update_use(op, key, b, p):
    fields(
        b,
        ["ref", "purpose", "direction"],
        ["speaker", "source_type", "start", "end", "lawyer", "prior", "reason"],
    )
    rec, ref = reference(op, b["ref"])
    op.allowed(rec["items"])
    if b.get("prior"):
        check(b.get("lawyer") is True)
        old = op.find(b["prior"], "use", fresh=True)
        check(old["prop"] == key and old["ref"] == b["ref"])
        op.allowed(old["items"])
        record = op.query(
            "SELECT mention_id FROM evidence_use WHERE id=:old AND case_id=:cid", old=old["id"]
        ).one()
        payload = {
            k: old[k]
            for k in ("prop", "entry", "ref", "quote", "speaker", "source_type", "start", "end")
        }
        payload.update(
            purpose=string(b["purpose"], 500),
            direction=enum(b["direction"], DIRECTIONS),
            reason=string(b.get("reason"), 500),
        )
        result = op.save(
            "use",
            "已核验",
            payload,
            old["items"],
            old["deps"],
            prior=old,
            prop_id=key,
            ref_id=old["ref"],
            mention_id=record.mention_id,
        )
        impact(op, [old["id"]], result["id"], "证据用途已修订")
    else:
        result = add_basis(op, key, p["items"], b, rec, ref)
    if b.get("lawyer") is True:
        affected = [
            r["id"]
            for r in op.rows.values()
            if r.get("prop") == key and r["kind"] in ("fact", "origin", "issue") and r["current"]
        ]
        impact(op, affected, result["id"], "新增或调整命题依据")
    return result


def proposition(op, key, b):
    return {
        "record": op.find(key, "proposition"),
        "relations": [r for r in op.rows.values() if r.get("prop") == key],
    }


def amount(b):
    value = option(b, "amount", 20)
    if value:
        check(re.fullmatch(r"[0-9]{1,18}(?:\.[0-9]{1,2})?", value))
    return value


def store_fact(op, prop, b, state, selected, prior=None, active=False, *, origin=None):
    values = {
        "prop": prop["id"],
        "uses": [u["id"] for u in selected],
        "statement": string(b["statement"], 1000),
        "amount": amount(b),
        "source": "LAWYER"
        if prior
        else origin or enum(b.get("source", "MANUAL"), ["MANUAL", "FIXTURE"]),
        "reason": option(b, "reason", 500),
        "scope": option(b, "scope", 500),
        "identity": enum(b.get("identity", "候选"), ["候选", "已确认", "已驳回"]),
    }
    if active:
        op.query(
            "UPDATE fact_version SET active=false WHERE firm_id=:firm AND case_id=:cid AND prop_id=:prop AND active",
            prop=prop["id"],
        )
    result = op.save(
        "fact",
        state,
        values,
        prop["items"] + [i for r in selected for i in r["items"]],
        values["uses"],
        prior=prior,
        prop_id=prop["id"],
        amount=values["amount"] or None,
        active=active,
    )
    for u in selected:
        op.insert("fact_source", prop_id=prop["id"], fact_id=result["id"], use_id=u["id"])
    return result


def candidate(op, key, b):
    fields(b, ["statement", "uses"], ["amount", "source", "lawyer"])
    prop = focus(op, key)
    op.match(prop["revision"])
    selected = links(op, key, b["uses"])
    return store_fact(op, prop, b, "候选", selected)


def verify(op, key, b):
    fields(
        b,
        ["decision", "statement", "uses", "reason", "scope"],
        ["amount", "identity", "current", "verify_uses"],
    )
    r = op.find(key, "fact")
    op.match(r["revision"])
    return _decide(op, r, b)


def _decide(op, r, b):
    key = r["id"]
    if not r["current"]:
        raise Problem(412)
    op.allowed(r["items"])
    p = focus(op, r["prop"])
    current = op.query(
        "SELECT id FROM fact_version WHERE prop_id=:p AND case_id=:cid AND active", p=p["id"]
    ).scalar()
    if (str(current) if current else "") != (b.get("current") or ""):
        raise Problem(412)
    if current:
        op.allowed(op.find(current, "fact")["items"])
    for k in ["reason", "scope"]:
        string(b[k], 500)
    state = enum(b["decision"], ["律师确认", "待核实", "存在争议", "已驳回"])
    if r["state"] in ("已驳回", "存在争议") and state != "待核实":
        conflict()
    together = b.get("verify_uses") is True
    selected = links(op, r["prop"], b["uses"], state == "律师确认" and not together)
    if state == "律师确认":
        check(any(u["direction"] == "正向" for u in selected))
        if together:
            check(op.manager and bool(p.get("origin")))
            for index, u in enumerate(selected):
                if u["state"] != "已核验":
                    revised = update_use(
                        op,
                        r["prop"],
                        {
                            "lawyer": True,
                            "prior": u["id"],
                            "ref": u["ref"],
                            "direction": u["direction"],
                            "purpose": u["purpose"],
                            "reason": b["reason"],
                        },
                        p,
                    )
                    selected[index] = {**u, "id": revised["id"]}
    active = not current or str(current) == key or state == "律师确认"
    res = store_fact(op, p, b, state, selected, r, active)
    op.insert(
        "fact_review",
        prop_id=r["prop"],
        input_id=key,
        output_id=res["id"],
        reviewer_id=op.viewer,
        reason=b["reason"],
        scope_note=b["scope"],
    )
    if current and active and str(current) != key:
        impact(op, [str(current)], res["id"], "新事实版本已替代")
    return res


def confirmation_checks(op):
    """工作区预览和提交使用同一规则。空字符串表示可以批量确认。"""
    facts = [r for r in op.rows.values() if r["kind"] == "fact" and r["current"]]
    counts = Counter(r["prop"] for r in facts if r["validity"] != "已被替代")
    valid_refs = {
        part["id"] for r in op.rows.values()
        if r["kind"] == "entry" and r["current"] and not r["impact"] and r["state"] == "已确认"
        for part in r["parts"]
    }

    def reason(r):
        if r["state"] not in ("候选", "待核实"):
            return r["state"]
        p = op.rows.get(r["prop"])
        if not p or not p["current"] or p["impact"] or r["impact"]:
            return "依据已变化，请单独复核"
        if counts[r["prop"]] != 1:
            return "同一命题存在多个版本，请单独决定"
        uses = [op.rows.get(uid) for uid in r["uses"]]
        if not uses or any(
            not u or u["kind"] != "use" or u["prop"] != p["id"] or not u["current"]
            or u["impact"] or u["ref"] not in valid_refs for u in uses
        ):
            return "依据缺失或已失效"
        if not any(u["direction"] == "正向" for u in uses):
            return "缺少正向依据"
        if any(u["direction"] == "待核" for u in uses):
            return "请先核对依据方向"
        if not p.get("origin") and any(u["state"] != "已核验" for u in uses):
            return "请先核验依据用途"
        if len(uses) > 100:
            return "单条事实关联依据超过单项核验范围"
        return ""

    return {r["id"]: reason(r) for r in facts}


def confirm_facts(op, key, b):
    """锁定案件并加载一次工作区，沿用单条确认的版本、核验和复核记录。"""
    fields(b, ["version", "facts", "reason", "scope", "verify_uses"])
    check(b["verify_uses"] is True)
    reason, scope = string(b["reason"], 500), string(b["scope"], 500)
    view = browse(op, None, {"view": "workspace"})
    if b["version"] != view["version"]:
        raise Problem(412)
    selected = b["facts"]
    check(isinstance(selected, list) and 0 < len(selected) <= len(view["fact_checks"]))
    rows = {}
    for item in selected:
        check(isinstance(item, dict))
        fields(item, ["id", "revision"])
        r = op.find(item["id"], "fact", fresh=True)
        if type(item["revision"]) is not int or item["revision"] != r["revision"]:
            raise Problem(412)
        check(r["prop"] not in rows and view["fact_checks"].get(r["id"]) == "")
        rows[r["prop"]] = r
    outputs = []
    for r in rows.values():
        decision = {
            "decision": "律师确认", "reason": reason, "scope": scope,
            "current": r["id"] if r["active"] else "",
            "verify_uses": any(op.rows[uid]["state"] != "已核验" for uid in r["uses"]),
            **{k: r[k] for k in ("statement", "uses", "identity", "amount")},
        }
        outputs.append(_decide(op, r, decision)["id"])
    op.meta["confirmed"] = len(outputs)
    return {"id": outputs[0], "confirmed": len(outputs), "ids": outputs}


def assess(op, key, b):
    fields(b, ["support", "reason"], ["gap"])
    r = op.find(key, "fact")
    op.allowed(r["items"])
    op.match(r["revision"])
    if not r["current"]:
        raise Problem(412)
    params = {
        "prop": r["prop"],
        "fact": key,
        "support": enum(b["support"], SUPPORT),
        "reason": string(b["reason"], 500),
        "gap": option(b, "gap", 500),
    }
    return op.save("assessment", "人工评估", params, r["items"], [key], fact_id=key)


def fact(op, key, b):
    return read_back(op, key, "fact")
