"""团队、授权及按当前成员关系过滤的查询。"""

import json
from datetime import UTC, datetime

from cryptography.fernet import InvalidToken
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from . import auth, review
from .access import actor, as_id, manage, membership
from .operations import conflict, fields, invalid, string
from .protocol import Problem
from .records import candidates, check_lead
from .transfer_state import change


def member_roles(person):
    if person.role == "律师助理":
        return ["assistant"]
    return ["counsel"] if person.can_lead or person.role == "协办律师" else []


def choices(ctx, case_id, purpose):
    scope = actor(ctx)
    case = membership(ctx, scope, case_id, lock=True)
    manage(case)
    present = set(
        ctx.db.scalars(
            text("""SELECT membership_id FROM case_member
        WHERE case_id=:cid AND active"""),
            {"cid": case.id},
        )
    )
    items = []
    for p in candidates(ctx.db, scope["firm"]):
        if purpose == "lead":
            roles = ["lead"] if p.can_lead and p.member_id != scope["mid"] else []
        elif purpose == "member":
            roles = member_roles(p) if p.member_id not in present else []
        else:
            invalid()
        if roles:
            items.append(
                {"member_id": str(p.member_id), "display_name": p.display_name, "roles": roles}
            )
    return {"items": items, "revision": case.revision}


def page(ctx, case, kind, params, query, order, limit, cursor):
    key = json.dumps(
        [case.member_id, case.case_role, case.revision, kind, params], default=str, sort_keys=True
    )
    offset = 0
    if cursor:
        try:
            scope, offset = json.loads(ctx.rt.cipher.decrypt(cursor.encode(), ttl=43200))
            if key != scope or not isinstance(offset, int) or offset < 0:
                raise Problem(400)
        except (InvalidToken, TypeError, ValueError):
            raise Problem(400) from None
    if kind == "grants":
        params["instant"] = instant(ctx)
    total = ctx.db.scalar(text("SELECT count(*) FROM (" + query + ") AS visible"), params)
    rows = (
        ctx.db.execute(
            text(query + " ORDER BY " + order + " LIMIT :lim OFFSET :start"),
            dict(params, lim=limit, start=offset),
        )
        .mappings()
        .all()
    )
    token = None
    if offset + limit < total:
        token = ctx.rt.cipher.encrypt(json.dumps([key, offset + limit]).encode()).decode()
    auth.touch(ctx)
    return {
        "items": jsonable_encoder([dict(row) for row in rows]),
        "total": total,
        "next_cursor": token,
        "case_revision": case.revision,
    }


def browse(ctx, case_id, kind, limit, cursor, grantee=None, action=None):
    scope = actor(ctx)
    case = membership(ctx, scope, case_id, lock=True)
    params = dict(scope, cid=case.id, viewer=case.member_id)
    if kind == "members":
        sql = """SELECT m.id,m.membership_id AS member_id,a.display_name,m.case_role AS role,
           'active' AS state,c.revision FROM case_member m
           JOIN firm_member f ON m.membership_id=f.id AND m.firm_id=f.firm_id
           JOIN account a ON a.id=f.account_id JOIN case_file c ON c.id=m.case_id
           WHERE m.firm_id=:firm AND m.case_id=:cid AND m.active AND f.active AND a.active"""
        return page(
            ctx,
            case,
            kind,
            params,
            sql,
            "m.is_lead DESC,m.joined_at NULLS FIRST,m.id",
            limit,
            cursor,
        )
    if kind == "grants":
        return grant_page(ctx, case, params, limit, cursor, grantee, action)
    return history(ctx, case, params, limit, cursor)


def add(op):
    fields(op.body, ("member_id", "role"))
    mid = as_id(op.body["member_id"], 400)
    role = op.body["role"]
    p = next((p for p in candidates(op.db, op.scope["firm"]) if p.member_id == mid), None)
    if not p or role not in member_roles(p):
        invalid()
    op.kind = "member"
    op.target = op.query(
        """INSERT INTO case_member(firm_id,case_id,membership_id,case_role)
          VALUES(:firm,:cid,:who,:role) RETURNING id""",
        who=mid,
        role=role,
    ).scalar_one()
    op.meta.update(name=p.display_name, role=role)
    return {"id": str(op.target), "role": role}


LATEST_HANDOVER = """SELECT id FROM case_audit WHERE firm_id=:firm AND case_id=:cid
            AND action='handover' AND outcome='ok' ORDER BY occurred_at DESC,id DESC LIMIT 1"""


def grant_page(ctx, case, params, limit, cursor, grantee, action):
    params["last_event"] = ctx.db.scalar(text(LATEST_HANDOVER), params) if case.manager else None
    sql = """SELECT id,grantee_id,grantor_id,action,scope_kind AS scope,levels,
       ARRAY(SELECT coalesce(item_id,task_id) FROM grant_object WHERE grant_id=case_grant.id) AS ids,
       valid_from,valid_until,revoked_at,prior_grant_id,revision,
         COALESCE(state='paused' AND valid_until>:instant AND paused_by=:last_event, false)
           AS can_confirm,
       CASE WHEN state IN ('active','paused') AND valid_until<=:instant THEN 'expired'
       ELSE state END AS state FROM case_grant WHERE case_id=:cid AND firm_id=:firm"""
    if not case.manager:
        sql += " AND grantee_id=:viewer"
    if grantee:
        params["who"] = as_id(grantee, 400)
        sql += " AND grantee_id=:who"
    if action:
        if action.lower() not in ACTIONS:
            invalid()
        sql += " AND action=:action"
        params["action"] = action.lower()
    return page(ctx, case, "grants", params, sql, "valid_from DESC,id DESC", limit, cursor)


def instant(ctx):
    return datetime.fromtimestamp(ctx.rt.now(), UTC)


def date(value):
    try:
        d = datetime.fromisoformat(value)
        if not d.tzinfo:
            invalid()
        return d
    except (ValueError, TypeError):
        invalid()


def expire(op):
    expired = op.query(
        """UPDATE case_grant SET state='expired',revision=revision+1
         WHERE case_id=:cid AND firm_id=:firm AND state IN ('active','paused')
         AND valid_until<=:now RETURNING action,grantee_id""",
        now=instant(op.ctx),
    )
    for row in expired:
        if row.action == "upload":
            change(op.db, op.cid, "isolated", row.grantee_id)


def participant(op, member):
    row = op.query(
        """SELECT m.id,m.case_role,a.display_name FROM case_member m
        JOIN firm_member f ON f.id=m.membership_id AND f.firm_id=m.firm_id
        JOIN account a ON a.id=f.account_id WHERE m.id=:who AND m.case_id=:cid AND m.firm_id=:firm
        AND NOT m.is_lead AND m.active AND f.active AND a.active""",
        who=member,
    ).one_or_none()
    if not row:
        invalid()
    return row


LAWYER_ACTIONS = (
    "verify_material",
    "confirm_split",
    "verify_fact",
    "confirm_origin",
    "resolve_conflict",
)
ACTIONS = ("upload", "read_original", "organize", "edit_split", *LAWYER_ACTIONS)


def limits(op, prior):
    if prior:
        old = op.query("SELECT * FROM case_grant WHERE id=:p", p=prior).one()
        ids = (
            op.query(
                "SELECT coalesce(item_id,task_id) FROM grant_object WHERE grant_id=:p", p=prior
            )
            .scalars()
            .all()
        )
        return old.action, old.scope_kind, old.levels, ids
    action = str(op.body["action"]).lower()
    scope = op.body["scope"]
    if scope == "case":
        scope = {"kind": "case", "ids": [], "levels": ["L1", "L2"]}
    if not isinstance(scope, dict) or action not in ACTIONS:
        invalid()
    fields(scope, ("kind", "ids", "levels"))
    kind = str(scope["kind"]).lower()
    ids, levels = scope["ids"], scope["levels"]
    if (
        kind not in ("case", "task", "item")
        or not isinstance(ids, list)
        or len(ids) > 100
        or bool(ids) == (kind == "case")
    ):
        invalid()
    if (
        not isinstance(levels, list)
        or not levels
        or any(v not in ("L1", "L2", "L3") for v in levels)
    ):
        invalid()
    ids = list({as_id(i, 400) for i in ids})
    table = "case_task" if kind == "task" else "intake_item"
    restriction = (
        " AND kind='supplement'"
        if kind == "task"
        else " AND receipt_no IS NOT NULL AND blocked_at IS NULL"
    )
    if kind == "task" and action == "upload":
        restriction += " AND owner_id=:owner AND state='open'"
    for obj in ids:
        if not op.query(
            f"SELECT 1 FROM {table} WHERE firm_id=:firm AND case_id=:cid AND id=:o" + restriction,
            o=obj,
            owner=as_id(op.body["grantee_id"], 400),
        ).scalar():
            invalid()
    return action, kind, sorted(set(levels)), ids


def issue(op, person, start, end, prior=None):
    action, kind, levels, ids = limits(op, prior)
    if action in LAWYER_ACTIONS and person.case_role != "counsel":
        invalid()
    op.meta.update(permission=action, scope=kind, levels=levels)
    op.kind = "grant"
    op.meta.update(name=person.display_name, until=end.isoformat())
    op.target = op.query(
        """INSERT INTO case_grant(firm_id,case_id,grantor_id,grantee_id,
          action,scope_kind,levels,valid_from,valid_until,state,prior_grant_id)
          VALUES(:firm,:cid,:issuer,:who,:act,:scope,:levels,:start,:end,'active',:prior)
          RETURNING id""",
        issuer=op.case.member_id,
        act=action,
        scope=kind,
        levels=levels,
        who=person.id,
        start=start,
        end=end,
        prior=prior,
    ).scalar_one()
    for identifier in ids:
        col = "item_id" if kind == "item" else "task_id"
        op.query(
            f"INSERT INTO grant_object(firm_id,case_id,grant_id,{col}) VALUES(:firm,:cid,:target,:val)",
            val=identifier,
        )
    return {"id": str(op.target), "state": "active", "revision": 1}


def grant(op):
    fields(op.body, ("grantee_id", "action", "scope", "valid_until"), ("valid_from",))
    limits(op, None)
    person = participant(op, as_id(op.body["grantee_id"], 400))
    now = instant(op.ctx)
    end = date(op.body["valid_until"])
    if end <= now or ("valid_from" in op.body and date(op.body["valid_from"]) > now):
        invalid()
    review.consume(op)
    expire(op)
    return issue(op, person, now, end)


def existing(op):
    op.kind = "grant"
    row = op.query("""SELECT * FROM case_grant
        WHERE id=:target AND case_id=:cid AND firm_id=:firm FOR UPDATE""").one_or_none()
    if not row:
        raise Problem(404)
    op.match(row.revision)
    if row.state not in ("active", "paused") or row.valid_until <= instant(op.ctx):
        conflict()
    return row


def revoke(op):
    fields(op.body, ("reason",))
    reason = string(op.body["reason"], 300)
    row = existing(op)
    review.consume(op)
    now = instant(op.ctx)
    op.query(
        """UPDATE case_grant SET state='revoked',revoked_at=:now,
        revoke_reason=:reason,revision=revision+1 WHERE id=:target""",
        reason=reason,
        now=now,
    )
    if row.action == "upload":
        change(op.db, op.cid, "isolated", row.grantee_id)
    op.meta.update(permission=row.action, reason=reason, grantee_id=str(row.grantee_id))
    return {"id": str(row.id), "revoked_at": now.isoformat(), "revision": row.revision + 1}


def end_member(op, mid, reason):
    now = instant(op.ctx)
    ids = (
        op.query(
            """UPDATE case_grant SET state='revoked',revoked_at=:now,
              revoke_reason=:reason,revision=revision+1 WHERE case_id=:cid AND firm_id=:firm
              AND grantee_id=:person AND state IN ('active','paused') RETURNING id""",
            now=now,
            reason=reason,
            person=mid,
        )
        .scalars()
        .all()
    )
    change(op.db, op.cid, "isolated", mid)
    op.meta["revoked"] = [str(i) for i in ids]
    op.query(
        """UPDATE case_member SET active=false,ended_at=:now WHERE id=:person
           AND case_id=:cid AND firm_id=:firm AND active""",
        now=now,
        person=mid,
    )
    return now


def remove(op):
    fields(op.body, ("reason",))
    op.kind = "member"
    reason = string(op.body["reason"], 300)
    person = participant(op, op.target)
    expire(op)
    if op.query("""SELECT 1 FROM case_grant WHERE case_id=:cid AND firm_id=:firm
          AND grantee_id=:target AND state IN ('active','paused')""").scalar():
        review.consume(op)
    ended = end_member(op, op.target, reason)
    op.meta.update(name=person.display_name, reason=reason)
    return {"id": str(person.id), "ended_at": ended.isoformat()}


def handover(op):
    fields(op.body, ("new_lead_id", "reason"))
    reason = string(op.body["reason"], 300)
    nxt = check_lead(op, op.body["new_lead_id"])
    if nxt == op.scope["mid"]:
        invalid()
    review.consume(op)
    expire(op)
    current = op.query(
        """SELECT id FROM case_member WHERE firm_id=:firm AND case_id=:cid
             AND membership_id=:nxt AND active""",
        nxt=nxt,
    ).scalar()
    end_member(op, op.case.member_id, reason)
    if current:
        end_member(op, current, reason)
    op.query(
        """INSERT INTO case_member(firm_id,case_id,membership_id,case_role,is_lead)
            VALUES(:firm,:cid,:nxt,'lead',true)""",
        nxt=nxt,
    )
    op.query("UPDATE case_file SET lead_id=:nxt WHERE id=:cid AND firm_id=:firm", nxt=nxt)
    change(op.db, op.cid, "paused")
    paused = [
        str(i)
        for i in op.query(
            """UPDATE case_grant SET state='paused',
            paused_by=:event,revision=revision+1 WHERE firm_id=:firm AND case_id=:cid
            AND state='active' RETURNING id""",
            event=op.event,
        ).scalars()
    ]
    name = op.query(
        """SELECT a.display_name FROM account a JOIN firm_member f ON f.account_id=a.id
           WHERE f.id=:nxt AND f.firm_id=:firm""",
        nxt=nxt,
    ).scalar_one()
    op.meta.update(
        reason=reason, old_lead=str(op.scope["mid"]), new_lead=str(nxt), name=name, paused=paused
    )
    return {"lead_id": str(nxt), "paused_grant_ids": paused}


def confirm(op):
    fields(op.body, ("valid_until",))
    prev = existing(op)
    latest = op.query(LATEST_HANDOVER).scalar()
    if prev.state != "paused" or prev.paused_by != latest:
        conflict()
    person = participant(op, prev.grantee_id)
    deadline = date(op.body["valid_until"])
    now = instant(op.ctx)
    if deadline > prev.valid_until or deadline <= now:
        invalid()
    review.consume(op)
    op.query("UPDATE case_grant SET state='confirmed',revision=revision+1 WHERE id=:target")
    if prev.action == "upload":
        change(op.db, op.cid, "uploading", prev.grantee_id)
    op.meta.update(prior_grant_id=str(prev.id))
    return dict(**issue(op, person, now, deadline, prev.id), prior_grant_id=str(prev.id))


def history(ctx, case, params, limit, cursor):
    sql = """SELECT e.id,e.request_id,e.occurred_at,e.actor_role,a.display_name AS actor_name,
            e.action,e.object_kind,e.object_id,e.outcome,e.reason_code,e.details
            FROM case_audit e JOIN account a ON a.id=e.actor_account_id
            WHERE e.firm_id=:firm AND e.case_id=:cid"""
    if not case.manager:
        sql += " AND e.actor_account_id=:uid AND e.actor_role<>'system'"
    return page(ctx, case, "audit", params, sql, "e.occurred_at DESC,e.id DESC", limit, cursor)
