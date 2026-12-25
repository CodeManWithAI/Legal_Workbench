"""两类来源按命题独立统计。冲突由人工登记、核对与处理。"""

from .ledger import focus, links, option
from .library import read_back, reference
from .operations import conflict, digest, fields, string
from .organization import check, enum
from .protocol import Problem

ISSUES = ["金额", "时间", "主体", "身份", "陈述", "事实", "法律关系", "证据关联"]
STEPS = {
    "待核查": ["核查中"],
    "重新核查": ["核查中"],
    "核查中": ["已有解释", "仍存在争议"],
    "已有解释": ["仍存在争议", "律师已处理"],
    "仍存在争议": ["核查中"],
    "律师已处理": ["核查中"],
}


def origin(op, key, b):
    p = focus(op, key)
    op.match(p["revision"])
    return add_group(op, p, b)


def judge(op, key, b):
    old = op.find(key, "origin")
    op.match(old["revision"])
    if not old["current"]:
        raise Problem(412)
    op.allowed(old["items"])
    return add_group(op, focus(op, old["prop"]), b, old)


def add_group(op, p, b, old=None):
    fields(
        b,
        ["uses", "dimension", "path", "relation", "reason"],
        ["missing", "origin_key", "independent", "decision", "lawyer"],
    )
    dim = enum(b["dimension"], ["MATERIAL", "INFORMATION"])
    if old:
        check(old["dimension"] == dim)
        state = enum(b.get("decision"), ["确认", "调整后确认", "驳回", "来源待核"])
    else:
        check(not b.get("decision"))
        state = "待核实"
    confirmed = state in ("确认", "调整后确认")
    rows = links(op, p["id"], b["uses"], confirmed)
    origin_key = option(b, "origin_key", 36)
    proof = []
    resources = []
    if origin_key:
        rec, part = reference(op, origin_key)
        op.allowed(rec["items"])
        proof.extend([rec["id"], part["unit_id"]])
        resources.extend(rec["items"])
    reason = string(b["reason"], 500)
    relation = string(b["relation"], 100)
    path = option(b, "path", 500)
    missing = option(b, "missing", 500)
    independent = confirmed and b.get("independent") is True
    if independent:
        check(origin_key and path and relation != "未知" and not missing)
    if not path or relation == "未知" or state == "来源待核":
        check(missing)
    if confirmed:
        check(origin_key and path and relation != "未知")
    selected = [u["id"] for u in rows]
    payload = {
        "prop": p["id"],
        "dimension": dim,
        "uses": selected,
        "origin_key": origin_key,
        "path": path,
        "relation": relation,
        "missing": missing,
        "reason": reason,
        "independent": independent,
    }
    res = op.save(
        "origin",
        state,
        payload,
        p["items"] + resources + [i for r in rows for i in r["items"]],
        selected + proof,
        prior=old,
        prop_id=p["id"],
        dimension=dim,
    )
    for uid in selected:
        op.insert(
            "origin_member",
            group_id=res["id"],
            use_id=uid,
            prop_id=p["id"],
            path=path,
            relation=relation,
        )
    return res


def counts(rows, prop):
    return {
        dim: len(
            {
                r["origin_key"]
                for r in rows
                if r["kind"] == "origin"
                and r["prop"] == prop
                and r["dimension"] == dim
                and r["current"]
                and not r["impact"]
                and r["independent"]
            }
        )
        for dim in ("MATERIAL", "INFORMATION")
    }


def group(op, key, b):
    res = read_back(op, key, "origin")
    return dict(**res, counts=counts(op.rows.values(), res["record"]["prop"]))


def check_conflicts(op, key, b, *, analysis=None):
    from . import directory, semantic_input
    from .intake_access import Transfer, denied

    fields(b, ["uses"])
    p = op.find(key, "proposition", fresh=True)
    op.match(p["revision"])
    op.allowed(p["items"])
    rows = links(op, key, b["uses"])
    check(len({r["ref"] for r in rows}) >= 2)
    if not any(
        all(action in op.rights[i] for i in op.used)
        for action in ("resolve_conflict", "edit_split")
    ):
        denied()
    texts = [r["quote"] for r in rows]
    snapshot = digest([str(op.viewer), key, b["uses"], texts])
    if analysis is None:
        def infer():
            if not directory.ENGINE.acquire(blocking=False):
                return snapshot, {}, None
            try:
                return snapshot, *semantic_input.related([t[:1000] for t in texts])
            finally:
                directory.ENGINE.release()

        return Transfer(infer)
    if isinstance(analysis, Problem):
        raise analysis
    before, matches, version = analysis
    if before != snapshot:
        raise Problem(412)
    pairs = sorted({tuple(sorted((i, j))) for i, j in matches.items()})
    op.meta.update(model=version, inputs=len(rows), pairs=len(pairs))
    return {
        "model": version,
        "count": len(rows),
        "truncated": sum(len(t) > 1000 for t in texts),
        "pairs": [[rows[i]["id"], rows[j]["id"]] for i, j in pairs],
    }


def issue(op, key, b):
    fields(b, ["uses", "issue_type", "question", "risk"], ["subject", "event", "lawyer"])
    p = focus(op, key)
    op.match(p["revision"])
    uses = links(op, key, b["uses"])
    kind = enum(b["issue_type"], ISSUES)
    question = string(b["question"], 500)
    risk = enum(b["risk"], ["普通", "重大"])
    identity = [
        key,
        kind,
        option(b, "subject"),
        option(b, "event"),
        sorted({u["ref"] for u in uses}),
    ]
    token = digest(identity)
    old = next(
        (
            r
            for r in op.rows.values()
            if r["kind"] == "issue" and r["issue_key"] == token and r["current"]
        ),
        None,
    )
    if old:
        return {"id": old["id"], "revision": old["revision"]}
    params = {
        "prop": key,
        "uses": b["uses"],
        "issue_type": kind,
        "question": question,
        "risk": risk,
        "subject": identity[2],
        "event": identity[3],
        "issue_key": token,
    }
    return op.save(
        "issue",
        "待核查",
        params,
        p["items"] + [i for r in uses for i in r["items"]],
        b["uses"],
        prop_id=key,
        issue_key=token,
    )


def resolve(op, key, b):
    fields(b, ["decision", "reason"], ["uses", "scope"])
    old = op.find(key, "issue")
    check(not old.get("case_pair"))
    op.allowed(old["items"])
    op.match(old["revision"])
    if not old["current"]:
        raise Problem(412)
    if b["decision"] not in STEPS[old["state"]]:
        conflict()
    selected = b.get("uses", old["uses"])
    rows = links(op, old["prop"], selected)
    payload = {
        k: old[k]
        for k in ("prop", "issue_type", "question", "risk", "subject", "event", "issue_key")
    }
    payload.update(uses=selected, reason=string(b["reason"], 500), scope=option(b, "scope", 500))
    if b["decision"] == "律师已处理":
        check(payload["scope"])
    return op.save(
        "issue",
        b["decision"],
        payload,
        old["items"] + [i for r in rows for i in r["items"]],
        selected,
        prior=old,
        prop_id=old["prop"],
        issue_key=old["issue_key"],
    )


def problem(op, key, b):
    result = read_back(op, key, "issue")
    # 重新核查是当前提示。历史逐版显示保存时的决定，不改变当前记录。
    result["history"] = [
        dict(row, state=row.get("prior_state", row["state"])) for row in result["history"]
    ]
    return result
