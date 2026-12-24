"""律所级数据。仅保存核查内容，不能从管理接口读取案件。"""

from copy import deepcopy
from datetime import date, datetime
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb
from sqlalchemy import text

from .access import actor, as_id
from .cause_catalog import BASE, BUILTINS, CATALOG, NAMES
from .operations import conflict, digest, fields, invalid, string
from .protocol import Problem

LIMITS = {
    "name": 80,
    "relation": 200,
    "issue": 300,
    "element": 300,
    "burden": 300,
    "defense": 250,
    "evidence": 300,
    "skills": 200,
    "tasks": 300,
}


def enabled(db):
    return bool(db.scalar(text("SELECT to_regclass('public.case_rule_profile') IS NOT NULL")))


def lock(db, firm):
    # 规则发布和案件锁定版本共用律所锁，避免预览校验与写入之间换版。
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:f AS text), 21))"), {"f": firm}
    )


def today():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def empty(pack_id, live=None):
    return {
        "id": pack_id,
        "revision": 0,
        "status": "published" if live else "draft",
        "active": True,
        "live": live,
        "pending": None,
        "draft": None,
    }


def library(db, firm):
    result = {p["id"]: empty(p["id"], p) for p in BUILTINS}
    rows = db.execute(
        text("""SELECT DISTINCT ON (pack_id) payload FROM rule_pack_event
        WHERE firm_id=:f ORDER BY pack_id,revision DESC"""),
        {"f": firm},
    )
    day = today()
    for row in rows:
        item = row.payload
        if item["pending"] and item["pending"]["effective"] <= day:
            item["live"], item["pending"] = item["pending"], None
        result[item["id"]] = item
    return result


def catalog(ctx):
    if not ctx.identity.can_lead or ctx.db.scalar(
        text("SELECT to_regclass('public.agent_flow') IS NOT NULL")
    ):
        return {}
    data = {"causes": CATALOG, "templates": BASE}
    if enabled(ctx.db):
        items = library(ctx.db, ctx.identity.firm_id)
        active = sorted(
            [p["live"] for p in items.values() if p["active"] and p["live"]], key=lambda p: p["id"]
        )
        data.update(packs=active, stamp=digest(active))
    return {"cause_catalog": data}


def admin(ctx, writing=False):
    scope = actor(ctx, writing=writing)
    if ctx.identity.role != "律所管理员":
        raise Problem(403, "DENIED")
    if not enabled(ctx.db):
        raise Problem(404)
    return scope


def index(ctx):
    scope = admin(ctx)
    events = ctx.db.execute(
        text("""SELECT e.pack_id,e.revision,e.action,e.created_at,
        a.display_name,e.payload FROM rule_pack_event e
        JOIN firm_member m ON m.firm_id=e.firm_id AND m.id=e.actor_id
        JOIN account a ON a.id=m.account_id WHERE e.firm_id=:firm
        ORDER BY e.created_at DESC,e.revision DESC"""),
        scope,
    )
    return {
        "items": list(library(ctx.db, scope["firm"]).values()),
        "causes": CATALOG,
        "builtins": BUILTINS,
        "today": today(),
        "history": [
            {
                "id": str(e.pack_id),
                "revision": e.revision,
                "action": e.action,
                "actor": e.display_name,
                "at": e.created_at.isoformat(),
                "content": e.payload["draft"] or e.payload["pending"] or e.payload["live"],
            }
            for e in events
        ],
    }


def validate(data):
    if not isinstance(data, dict):
        invalid()
    fields(data, (*LIMITS, "effective", "causes"))
    causes = data["causes"]
    if (
        not isinstance(causes, list)
        or not causes
        or len(causes) > len(NAMES)
        or any(not isinstance(k, str) or k not in NAMES for k in causes)
        or len(set(causes)) != len(causes)
    ):
        invalid()
    try:
        effective = date.fromisoformat(data["effective"]).isoformat()
    except (ValueError, TypeError):
        invalid()
    return {
        **{k: string(data[k], n) for k, n in LIMITS.items()},
        "causes": sorted(causes),
        "effective": effective,
    }


def transition(item, action, body):
    status = item["status"]
    if action == "save":
        if status not in ("draft", "published") or item["pending"]:
            conflict()
        draft = validate(body["content"])
        draft.update(id=item["id"], version=(item["live"] or {}).get("version", 0) + 1)
        item.update(status="draft", draft=draft)
    elif action in ("enable", "disable"):
        if not (item["live"] or item["pending"]) or item["active"] == (action == "enable"):
            conflict()
        item["active"] = action == "enable"
    elif action == "return" and status in ("review", "approved"):
        item["status"] = "draft"
    elif action == "submit" and status == "draft" and item["draft"]:
        item["status"] = "review"
    elif action == "approve" and status == "review":
        item["status"] = "approved"
    elif action == "publish" and status == "approved":
        publish = item["draft"]
        item["pending" if publish["effective"] > today() else "live"] = publish
        item.update(status="published", draft=None)
    else:
        conflict()
    item["revision"] += 1


def change(ctx, body):
    scope = admin(ctx, writing=True)
    headers = ctx.request.headers
    key = as_id(headers.get("Idempotency-Key"), 400)
    action = string(body.get("action"), 20)
    fields(body, ("action", "id", "content") if action == "save" else ("action", "id"))
    pid = str(as_id(body["id"], 400))
    lock(ctx.db, scope["firm"])
    receipt = ctx.db.execute(
        text("""SELECT pack_id,revision,body_digest FROM rule_pack_event
        WHERE firm_id=:firm AND actor_id=:mid AND write_key=:key"""),
        dict(scope, key=key),
    ).first()
    signature = digest(body)
    if receipt:
        if signature != receipt.body_digest:
            raise Problem(409, "KEY_CONFLICT")
        return {"id": pid, "revision": receipt.revision}
    items = library(ctx.db, scope["firm"])
    if pid not in items and action != "save":
        raise Problem(404)
    item = deepcopy(items.get(pid, empty(pid)))
    if headers.get("If-Match") != f'"{item["revision"]}"':
        raise Problem(412)
    transition(item, action, body)
    ctx.db.execute(
        text("""INSERT INTO rule_pack_event
        (firm_id,pack_id,revision,actor_id,write_key,body_digest,action,payload)
        VALUES (:firm,:pid,:rev,:mid,:key,:sig,:act,:payload)"""),
        dict(
            scope,
            pid=pid,
            rev=item["revision"],
            key=key,
            sig=signature,
            act=action,
            payload=Jsonb(item),
        ),
    )
    return {"id": pid, "revision": item["revision"]}
