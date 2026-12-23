"""从当次获准的矩阵与原件重建论证范围。只把内容版本纳入依赖。"""

import os
from datetime import date, datetime, timedelta
from uuid import uuid5

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import argument_checks, argument_roles, evidence_graph, legal_citations, reasoning
from .access import as_id, manage
from .operations import digest, fields, invalid, string
from .organization import check
from .protocol import Problem

ZERO = "0.000000"
ANCHORS = {
    "element": ("row", "reasoning_id", "M"),
    "fact": ("fact", "fact_id", "F"),
    "evidence": ("unit", "unit_id", "E"),
    "law": ("law", "citation_id", "L"),
}


def standard():
    return os.getenv("CASEAXIS_ARGUMENT_STANDARD") == "1"


def limited():
    return standard() and os.getenv("CASEAXIS_ARGUMENT_LIMITED") == "1"


def phases(mode="standard"):
    if mode == "limited":
        return (
            ["draft", "preread", "challenge", "response", "followup", "rebuttal", "review"]
            if limited()
            else []
        )
    return ["draft", "preread", "challenge", "response", "review"] if standard() else ["draft"]


def enabled(db):
    return os.getenv("CASEAXIS_ARGUMENTS") == "1" and db.scalar(
        text(
            "SELECT to_regclass('public.argument_plan') IS NOT NULL AND to_regclass('public.agent_flow') IS NULL"
        )
    )


def authorize(op):
    if not enabled(op.db):
        raise Problem(404)
    manage(op.case)


def local_route():
    return argument_roles.local_route()


def selection(b):
    fields(
        b,
        (
            "mode",
            "side",
            "opponent",
            "issue",
            "rows",
            "cutoff",
            "as_of",
            "route_id",
            "max_rounds",
            "amount_cap",
            "excluded",
            "actual_statements",
        ),
        ("group_reason", "parent_run_id"),
    )
    check(
        type(b["max_rounds"]) is int
        and (
            (b["mode"] == "standard" and b["max_rounds"] == 1)
            or (b["mode"] == "limited" and limited() and b["max_rounds"] == 2)
        )
    )
    check(
        b["side"] in ("claimant", "respondent")
        and isinstance(b["actual_statements"], list)
        and len(b["actual_statements"]) <= 100
    )
    check(b["route_id"] in ("manual", "local-verified") and b["amount_cap"] == ZERO)
    for name in ("issue", "opponent"):
        if string(b[name], 300) != b[name]:
            invalid()
    try:
        cutoff = datetime.fromisoformat(b["cutoff"])
        if not cutoff.tzinfo or date.fromisoformat(b["as_of"]).isoformat() != b["as_of"]:
            invalid()
    except (ValueError, TypeError):
        invalid()
    check(isinstance(b["rows"], list) and 1 <= len(b["rows"]) <= 20)
    check(isinstance(b["excluded"], list) and len(b["excluded"]) <= 20)
    if len(b["rows"]) > 1 or "group_reason" in b:
        string(b.get("group_reason"), 1000)
    seen = set()
    for group in ("rows", "excluded"):
        for item in b[group]:
            if not isinstance(item, dict):
                invalid()
            fields(item, ("id", "revision" if group == "rows" else "reason"))
            ident = str(as_id(item["id"], 400))
            check(ident == item["id"] and ident not in seen)
            seen.add(ident)
            if group == "excluded":
                string(item["reason"], 1000)
            elif type(item["revision"]) is not int or item["revision"] < 1:
                invalid()
    return cutoff


def board(op):
    result = reasoning.reasoning_view(op, None, {})
    # 派单产生的版本携带相同正文和律师决定。锁定原决定的版本。
    anchors = {}
    for v in reasoning.versions(op):
        if not v.task_id:
            anchors.setdefault(str(v.element_id), str(v.id))
    return result, anchors


def prepare(op, b, data, anchors, *, initial=False):
    cutoff = selection(b)
    available = reasoning.references(data)
    matrix = {row["id"]: row for row in data["rows"]}
    chosen = []
    for ref in b["rows"] + b["excluded"]:
        row = matrix.get(ref["id"])
        if not row:
            raise Problem(404)
        if initial and ref.get("revision", row["revision"]) != row["revision"]:
            raise Problem(412)
        check(row["issue"] == b["issue"] and (not chosen or row["claim"] == chosen[0]["claim"]))
        if "revision" in ref:
            if row["state"] != "CONFIRMED":
                raise Problem(412)
            chosen.append(row)
    chosen.sort(key=lambda row: row["id"])
    ids = [row["id"] for row in chosen]
    issue_key = uuid5(op.viewer, digest(ids))
    sources, links, rows = [], {}, []
    uncovered = ["仅包含选定要件及其关联依据"]
    if not b["actual_statements"]:
        uncovered.append("当前范围未核实对方实际陈述")
    elif initial and not standard():
        check(False)
    uncovered.extend("排除要件：" + ref["reason"] for ref in b["excluded"])
    blockers = []
    counts = dict.fromkeys(ANCHORS, 0)

    def add(kind, key, version, content, metadata, level=None):
        if (kind, key) in links:
            return links[kind, key]
        counts[kind] += 1
        check(counts[kind] <= 100)
        alias = f"{ANCHORS[kind][2]}{counts[kind]:02}"
        links[kind, key] = alias
        sources.append(
            {
                "alias": alias,
                "kind": kind,
                "id": key,
                "version": str(version),
                "text": content,
                "metadata": metadata,
                "sensitivity": level,
            }
        )
        return alias

    def evidence(key):
        source = available["sources"][key]
        item = source["item_id"]
        op.allowed([item])
        if op.raw[item].received_at > cutoff:
            raise Problem(422, "BAD_REFERENCE")
        return add(
            "evidence",
            key,
            source["file_version_id"] + "/" + str(source["revision"]),
            source["quote"],
            source,
            op.docs[item]["sensitivity"],
        )

    confirmed = {
        f["id"]: refs for f, refs in evidence_graph.confirmed(op.rows, available["sources"])
    }
    for row in chosen:
        anchor = anchors[row["id"]]
        meta = {k: row[k] for k in (*reasoning.TEXT, *reasoning.LINKS, "decision_reason", "state")}
        alias = add("element", row["id"], anchor, row["element"], meta)
        support = [evidence(k) for k in row["support_ids"]]
        counter = [evidence(k) for k in row["counter_ids"]]
        facts, laws = [], []
        for key in row["fact_ids"]:
            fact = available["facts"][key]
            refs = []
            for uid, direction in confirmed[key]:
                ref = evidence(uid)
                refs.append([ref, direction])
                if direction == "待核":
                    uncovered.append(ref + " 的证明方向待核")
                elif direction == "正向" and ref not in support:
                    support.append(ref)
                elif direction == "反向" and ref not in counter:
                    counter.append(ref)
            origins = sorted(
                (r["id"], r["revision"], r["state"], r["impact"])
                for r in op.rows.values()
                if r["kind"] == "origin" and r["current"] and r["prop"] == op.rows[key]["prop"]
            )
            facts.append(
                add(
                    "fact",
                    key,
                    op.rows[key]["revision"],
                    fact["text"],
                    dict(fact, refs=refs, origins=origins),
                )
            )
        for key in row["citation_ids"]:
            law = available["citations"][key]
            label = " · ".join(
                law[k]
                for k in ("title", "locator", "version", "conditions", "similarity", "difference")
                if law[k]
            )
            ref = add("law", key, law["version"], "律师登记，非条文原文 · " + label, law)
            laws.append(ref)
            if legal_citations.issues(dict(law, as_of=b["as_of"])):
                blockers.append(ref + " 在适用时点缺少有效版本，请回法律检索核对")
        uncovered.extend(alias + " " + w for w in row["warnings"])
        if row["gap"]:
            uncovered.append(alias + " " + row["gap"])
        rows.append(
            {
                "alias": alias,
                "element": row["element"],
                "burden": row["burden"],
                "gap": row["gap"],
                "reason": row["decision_reason"],
                "facts": facts,
                "laws": laws,
                "support": support,
                "counter": counter,
            }
        )
    statements = []
    seen = set()
    for item in b["actual_statements"]:
        check(isinstance(item, dict))
        fields(item, ("unit_id", "speaker", "confirmed", "quote"))
        uid = str(as_id(item["unit_id"], 422))
        if ("evidence", uid) not in links:
            raise Problem(404)
        check(item["confirmed"] is True and item["speaker"] == b["opponent"] and uid not in seen)
        check(item["quote"] == available["sources"][uid]["quote"] and len(item["quote"]) <= 4000)
        seen.add(uid)
        statements.append(
            {
                "alias": links["evidence", uid],
                "speaker": item["speaker"],
                "quote": item["quote"],
                "confirmed": True,
            }
        )
    return dict(
        actual_statements=statements,
        issue_key=str(issue_key),
        claim=chosen[0]["claim"],
        row_ids=ids,
        rows=rows,
        sources=sources,
        uncovered=uncovered,
        blockers=blockers,
        **{k: b[k] for k in ("issue", "side", "opponent", "cutoff", "as_of")},
    )


def public_sources(scope):
    return [{k: s[k] for k in ("id", "alias", "kind", "version", "text")} for s in scope["sources"]]


def context(scope):
    return dict(
        {
            k: scope[k]
            for k in (
                "claim",
                "issue",
                "side",
                "opponent",
                "cutoff",
                "as_of",
                "rows",
                "actual_statements",
            )
        },
        sources=[{k: v for k, v in s.items() if k != "id"} for s in public_sources(scope)],
        parts=[],
    )


def parent_run(op, request, scope):
    if "parent_run_id" not in request:
        return None
    parent = op.query(
        """SELECT * FROM argument_run WHERE id=:parent AND owner_id=:viewer
             AND case_id=:cid AND firm_id=:firm AND purpose='ARGUMENT' AND mode=:mode
             AND issue_key=:issue FOR UPDATE""",
        parent=as_id(request["parent_run_id"], 400),
        mode=request["mode"],
        issue=scope["issue_key"],
    ).first()
    if not parent:
        raise Problem(404)
    if parent.state not in ("STALE", "CANCELLED", "APPROVED", "RESERVED", "FAILED") and (
        parent.state not in ("AWAITING_REVIEW", "BLOCKED")
        or valid(op, load_plan(op, parent.plan_id))
    ):
        raise Problem(409, "STATE_CONFLICT")
    return parent


def argument_plan(op, key, b):
    scope = prepare(op, b, *board(op), initial=True)
    parent = parent_run(op, b, scope)
    snapshot = op.insert(
        "argument_snapshot",
        owner_id=op.viewer,
        issue_key=scope["issue_key"],
        previous_id=parent.snapshot_id if parent else None,
        claim=scope["claim"],
        issue=b["issue"],
        side=b["side"],
        opponent=b["opponent"],
        cutoff=b["cutoff"],
        as_of=b["as_of"],
        payload=Jsonb(scope),
        digest=digest(scope),
    )
    for src in scope["sources"]:
        kind, anchor, _ = ANCHORS[src["kind"]]
        ref = src["version"] if kind == "row" else src["id"]
        op.insert(
            "argument_source",
            snapshot_id=snapshot,
            alias=src["alias"],
            kind=kind,
            digest=digest(src),
            payload=Jsonb(src),
            sensitivity=src["sensitivity"],
            verified_by=op.viewer
            if any(st["alias"] == src["alias"] for st in scope["actual_statements"])
            else None,
            **{anchor: ref},
        )
    route = local_route() if b["route_id"] != "manual" else None
    blockers = scope["blockers"].copy()
    if not route:
        blockers.append("生成模型未就绪，当前仅支持人工起稿")
    else:
        try:
            packet = argument_roles.prepare(snapshot, digest(scope), "draft", context(scope))
            if not argument_roles.fits(packet, route):
                blockers.append("当前完整范围超过模型输入上限，请重新选择要件，不自动裁去反证")
        except ValueError:
            blockers.append("输入不符合我方论证契约，请复核所选依据")
    expires = op.now + timedelta(minutes=15)
    payload = {
        "request": b,
        "route": route,
        "blockers": blockers,
        "phases": phases(b["mode"]),
        "prompt_versions": {p: argument_roles.version(p, b["mode"]) for p in phases(b["mode"])},
    }
    if parent and limited():
        from .argument_pipeline import changes

        payload["changes"] = changes(load_plan(op, parent.plan_id).scope, scope)
    fp = digest([str(snapshot), digest(scope), payload, expires.isoformat()])
    quote = {"amount": ZERO, "currency": "CNY", "steps": payload["phases"] if route else []}
    plan_id = op.insert(
        "argument_plan",
        owner_id=op.viewer,
        snapshot_id=snapshot,
        mode=b["mode"],
        digest=fp,
        expires_at=expires,
        payload=Jsonb(payload),
        quote=Jsonb(quote),
    )
    op.target = plan_id
    return preview(str(plan_id), str(snapshot), fp, expires, payload, scope)


def preview(plan, snapshot, fp, expires, payload, scope):
    route = payload["route"]
    return {
        "plan_id": plan,
        "snapshot_id": snapshot,
        "digest": fp,
        "expires_at": expires.isoformat(),
        "quote": ZERO,
        "can_start": not payload["blockers"],
        "can_draft": True,
        "changes": payload.get("changes"),
        "mode": payload["request"]["mode"],
        "blockers": payload["blockers"],
        "uncovered": scope["uncovered"],
        "sources": public_sources(scope),
        "differences": argument_checks.differences(scope),
        "steps": [
            {k: route[k] for k in ("model", "version", "input_limit", "output_limit", "timeout")}
            | {"phase": phase, "location": "local"}
            for phase in payload["phases"]
        ]
        if route
        else [],
    }


def load_plan(op, key):
    row = op.query(
        """SELECT p.*,s.payload AS scope,s.digest AS fingerprint,s.issue_key
        FROM argument_plan p JOIN argument_snapshot s ON s.id=p.snapshot_id
        WHERE p.id=:id AND p.owner_id=:viewer AND p.firm_id=:firm AND p.case_id=:cid""",
        id=as_id(key),
    ).first()
    if not row:
        raise Problem(404)
    return row


def valid(op, plan, current=None):
    try:
        scope = prepare(op, plan.payload["request"], *(current or board(op)))
    except Problem:
        return False
    return digest(scope) == plan.fingerprint


def validate_plan(op, b, *, automatic=False):
    plan = load_plan(op, b["plan_id"])
    if plan.mode == "practice":
        raise Problem(404)
    if b["digest"] != plan.digest or plan.expires_at <= op.now or not valid(op, plan):
        raise Problem(412)
    if automatic:
        if plan.payload["blockers"]:
            raise Problem(409, "REVIEW_BLOCKED")
        if (
            plan.payload["phases"] != phases(plan.mode)
            or plan.payload.get("prompt_versions")
            != {p: argument_roles.version(p, plan.mode) for p in phases(plan.mode)}
            or not plan.payload["route"]
            or plan.payload["route"] != local_route()
        ):
            raise Problem(412)
    return plan


def replay_plan(op, receipt):
    plan = load_plan(op, receipt["plan_id"])
    if not valid(op, plan) or plan.payload["phases"] != phases(plan.mode):
        raise Problem(412)
    return preview(
        str(plan.id), str(plan.snapshot_id), plan.digest, plan.expires_at, plan.payload, plan.scope
    )


def argument_draft(op, key, b):
    fields(b, ("plan_id", "digest", "text"))
    plan = validate_plan(op, b)
    op.target = op.insert(
        "argument_draft", plan_id=plan.id, owner_id=op.viewer, body=string(b["text"], 4000)
    )
    return {"id": str(op.target)}
