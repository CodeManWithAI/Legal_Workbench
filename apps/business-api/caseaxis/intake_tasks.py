"""案件收件选项及补证任务。"""

from .access import as_id, manage
from .intake_access import LIMITS, denied
from .operations import fields, invalid, string


def people(op):
    return (
        op.query("""SELECT m.id AS owner_id,m.membership_id AS receiver_id,a.display_name
         FROM case_member m JOIN firm_member f ON m.membership_id=f.id
         JOIN account a ON a.id=f.account_id
         WHERE m.firm_id=:firm AND m.case_id=:cid AND m.active AND f.active AND a.active
         ORDER BY m.is_lead DESC,a.display_name""")
        .mappings()
        .all()
    )


def visible(op):
    if not op.actions:
        denied()


def tasks(op):
    rows = op.query("""SELECT id,title,owner_id,state,kind,revision,related_id FROM case_task
         WHERE firm_id=:firm AND case_id=:cid ORDER BY created_at DESC""").mappings()
    g = op.grants.get("upload")
    return {
        "items": [
            dict(r)
            for r in rows
            if op.manager
            or (
                g
                and r.kind == "supplement"
                and r.owner_id == op.viewer
                and (g.scope_kind == "case" or r.id in g.ids)
            )
        ]
    }


def options(op):
    from . import parse_formats

    return {
        "actions": op.actions,
        "manager": op.manager,
        "viewer": op.viewer,
        "limits": LIMITS,
        **parse_formats.options(op),
        "grants": {
            k: {
                "kind": g.scope_kind,
                "ids": g.ids,
                "levels": g.levels,
                "valid_until": g.valid_until,
            }
            for k, g in sorted(op.grants.items())
        },
        "people": [dict(p) for p in people(op)] if "upload" in op.actions else [],
        "tasks": tasks(op)["items"],
    }


def create_task(op):
    fields(op.body, ("owner_id", "title"))
    owner = as_id(op.body["owner_id"], 400)
    if owner not in {p.owner_id for p in people(op)}:
        invalid()
    op.kind = "task"
    op.target = op.query(
        """INSERT INTO case_task(firm_id,case_id,owner_id,kind,title)
            VALUES(:firm,:cid,:owner,'supplement',:title) RETURNING id""",
        owner=owner,
        title=string(op.body["title"], 300),
    ).scalar_one()
    return {"id": op.target, "state": "open", "revision": 1}


def manager(op):
    manage(op.case)
