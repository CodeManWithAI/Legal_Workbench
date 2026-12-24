"""同案策略的追加式版本与决定。Workspace 在案件锁内重新鉴权并提交审计。"""

from datetime import datetime

from psycopg.types.json import Jsonb

from . import argument_scope
from .access import as_id
from .operations import conflict, digest, fields, string
from .organization import check
from .protocol import Problem
from .strategy_preview import validate


def history(op):
    b = op.strategy
    versions, events = [], []
    if b.comparison:
        versions = op.query(
            """SELECT * FROM strategy_version WHERE comparison_id=:c
            AND owner_id=:viewer AND firm_id=:firm AND case_id=:cid ORDER BY revision DESC""",
            c=b.comparison,
        ).all()
        events = op.query(
            """SELECT * FROM strategy_decision WHERE comparison_id=:c
            AND actor_id=:viewer AND firm_id=:firm AND case_id=:cid ORDER BY revision DESC""",
            c=b.comparison,
        ).all()
    for v in versions:
        if v.payload["items"]:
            op.allowed(v.payload["items"])
    for e in events:
        if e.item_id:
            op.allowed([str(e.item_id)])
    return versions, events


def anchors(scope):
    return {
        s["alias"]: digest([s["kind"], s["id"], s["version"], s["text"]]) for s in scope["sources"]
    }


def affected(op, v, events):
    """引用按来源标识和版本比较，不能把新快照里的同号别名当成旧来源。"""
    current = set(anchors(op.strategy.plan.scope).values())
    flagged = {e.path_key for e in events if e.version_id == v.id and e.action == "flag"}
    return [
        p["key"]
        for p in v.payload["draft"]["paths"]
        if p["key"] in flagged
        or any(v.payload["anchors"][a] not in current for a in p["support"] + p["counter"])
    ]


def limits(b):
    return {
        "scope": b.decision.scope,
        "risks": b.decision.residual_risks,
        "effect": b.decision.strategy_effect,
        "uncovered": b.plan.scope["uncovered"],
    }


def strategy_detail(op, key, body):
    b = op.strategy
    versions, events = history(op)
    rev = {v.id: v.revision for v in versions}
    live = {sig: alias for alias, sig in anchors(b.plan.scope).items()}
    return dict(
        limits(b),
        basis=b.signature,
        revision=len(events) + 1,
        sources=argument_scope.public_sources(b.plan.scope),
        items=[
            {
                "id": k,
                "name": d["original_name"],
                "receipt": d["receipt_no"],
                "new": op.raw[k].received_at > datetime.fromisoformat(b.plan.scope["cutoff"]),
            }
            for k, d in op.docs.items()
            if d["source_check"] == "CHECKED"
        ],
        versions=[
            {
                "id": str(v.id),
                "number": v.revision,
                "current": v.basis_digest == b.signature,
                "draft": v.payload["draft"],
                "checks": v.payload["checks"],
                "limits": v.payload["limits"],
                "aliases": {
                    a: live[mark] for a, mark in v.payload["anchors"].items() if mark in live
                },
                "affected": affected(op, v, events),
            }
            for v in versions
        ],
        events=[
            {
                "action": e.action,
                "reason": e.reason,
                "number": rev[e.version_id],
                "path": e.path_key,
                "item": str(e.item_id) if e.item_id else None,
                "actor": str(e.actor_id),
                "at": e.created_at.isoformat(),
            }
            for e in events
        ],
    )


def state(op, body):
    versions, events = history(op)
    op.match(len(events) + 1)
    if body["basis"] != op.strategy.signature:
        raise Problem(412)
    return (versions[0] if versions else None), events


def strategy_preview(op, key, body):
    fields(body, ("basis", "draft"))
    state(op, body)
    return dict(limits(op.strategy), checks=validate(body["draft"], op.strategy.plan.scope))


def record(op, v, events, action, reason, path=None, item=None):
    n = len(events) + 1
    ident = op.insert(
        "strategy_decision",
        comparison_id=v.comparison_id,
        version_id=v.id,
        revision=n,
        actor_id=op.viewer,
        action=action,
        reason=string(reason, 1000),
        path_key=path,
        item_id=item,
    )
    return {"id": str(ident), "version_id": str(v.id), "revision": n + 1}


def strategy_version(op, key, body):
    fields(body, ("basis", "draft", "reason", "confirmed"))
    previous, events = state(op, body)
    b = op.strategy
    draft = body["draft"]
    checks = validate(draft, b.plan.scope)
    check(body["confirmed"] is True)
    action = "create"
    if previous:
        action = "modify"
        if previous.basis_digest != b.signature or affected(op, previous, events):
            action = "reassess"
            # 补件关联后必须另经正式论证复查。改名、删除路径或重存不能绕开。
            if previous.basis_digest == b.signature:
                conflict()
    comparison = b.comparison or op.insert(
        "strategy_comparison",
        owner_id=op.viewer,
        issue_key=b.run.issue_key,
        subject_digest=b.subject,
    )
    snapshot = b.run.snapshot_id
    sources = {
        s.alias: s.id
        for s in op.query(
            """SELECT id,alias FROM argument_source
        WHERE snapshot_id=:s AND case_id=:cid AND firm_id=:firm""",
            s=snapshot,
        )
    }
    items = sorted(
        {s["metadata"]["item_id"] for s in b.plan.scope["sources"] if s["kind"] == "evidence"}
    )
    ident = op.insert(
        "strategy_version",
        comparison_id=comparison,
        owner_id=op.viewer,
        issue_key=b.run.issue_key,
        run_id=b.run.id,
        snapshot_id=snapshot,
        review_set=b.decision.review_set,
        argument_decision_id=b.decision.id,
        content_digest=b.decision.content_digest,
        basis_digest=b.signature,
        previous_id=previous.id if previous else None,
        revision=previous.revision + 1 if previous else 1,
        payload=Jsonb(
            {
                "draft": draft,
                "checks": checks,
                "anchors": anchors(b.plan.scope),
                "items": items,
                "limits": limits(b),
            }
        ),
    )
    for path in draft["paths"]:
        for relation in ("support", "counter"):
            for alias in path[relation]:
                op.insert(
                    "strategy_reference",
                    version_id=ident,
                    snapshot_id=snapshot,
                    source_id=sources[alias],
                    path_key=path["key"],
                    relation=relation,
                )
    v = op.query("SELECT id,comparison_id FROM strategy_version WHERE id=:v", v=ident).one()
    return record(op, v, events, action, body["reason"])


def strategy_decision(op, key, body):
    fields(body, ("basis", "version_id", "action", "reason"), ("path", "item_id"))
    v, events = state(op, body)
    if not v or v.basis_digest != op.strategy.signature or str(v.id) != body["version_id"]:
        raise Problem(412)
    action = body["action"]
    check(action in ("select", "defer", "return", "flag"))
    checks = validate(v.payload["draft"], op.strategy.plan.scope)
    path = body.get("path")
    if action in ("select", "flag"):
        check(isinstance(path, str) and path in checks)
    else:
        check("path" not in body)
    item = None
    if action == "flag":
        item = as_id(body.get("item_id"), 422)
        op.allowed([str(item)])
        if any(e.version_id == v.id and e.item_id == item and e.path_key == path for e in events):
            conflict()
    else:
        check("item_id" not in body)
    if action == "select" and (
        checks[path]["blocked"]
        or path in affected(op, v, events)
        or any(e.version_id == v.id and e.action == "return" for e in events)
    ):
        raise Problem(409, "REVIEW_BLOCKED")
    return record(op, v, events, action, body["reason"], path, item)
