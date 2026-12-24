"""主办在建案或编辑资料时显式选用发布版本，后续发布不改写已绑定内容。"""

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import rule_packs
from .cause_catalog import BASE, CATALOG, NAMES
from .operations import invalid
from .protocol import Problem


def match(packs, code):
    return [p for p in packs if code in p["causes"]]


def impact(db, firm, cid, mid):
    counts = db.execute(
        text("""
        WITH owner AS (SELECT id FROM case_member
          WHERE firm_id=:firm AND case_id=:cid AND membership_id=:mid AND is_lead AND active)
        SELECT
          (SELECT count(*) FROM reasoning_element WHERE owner_id IN (SELECT id FROM owner)) AS elements,
          (SELECT count(*) FROM reasoning_version WHERE author_id IN (SELECT id FROM owner)
             AND task_id IS NOT NULL) AS tasks,
          (SELECT count(*) FROM argument_run WHERE owner_id IN (SELECT id FROM owner)) AS reports,
          (SELECT count(*) FROM strategy_version WHERE owner_id IN (SELECT id FROM owner)) AS strategies
    """),
        {"firm": firm, "cid": cid, "mid": mid},
    )
    return dict(counts.mappings().one())


def latest(db, firm, cid):
    return db.scalar(
        text("""SELECT payload FROM case_rule_profile WHERE firm_id=:f
        AND case_id=:c ORDER BY revision DESC LIMIT 1"""),
        {"f": firm, "c": cid},
    )


def detail(ctx, cid):
    db, who = ctx.db, ctx.identity
    if not rule_packs.enabled(db):
        return {}
    rows = db.execute(
        text("""SELECT p.payload,p.created_at,a.display_name
        FROM case_rule_profile p JOIN firm_member m ON m.id=p.actor_id AND m.firm_id=p.firm_id
        JOIN account a ON a.id=m.account_id WHERE p.firm_id=:f AND p.case_id=:c
        ORDER BY p.revision DESC"""),
        {"f": who.firm_id, "c": cid},
    )
    history = [dict(r.payload, at=r.created_at.isoformat(), actor=r.display_name) for r in rows]
    return {
        "rules": {"history": history, "impact": impact(db, who.firm_id, cid, who.membership_id)}
    }


def bind(op, row, lead, old=None):
    changed = old is None or any(old[k] != row[k] for k in ("case_type", "cause"))
    confirmation = op.body.get("confirm_cause")
    if not changed and confirmation is None:
        return
    group = CATALOG.get(row["case_type"], {})
    if changed and row["cause"] in NAMES.values() and row["cause"] not in group.values():
        invalid()
    if not rule_packs.enabled(op.db):
        if confirmation is not None:
            invalid()
        return
    firm, mid = op.scope["firm"], op.scope["mid"]
    prior = latest(op.db, firm, op.cid)
    packs, code = [], None
    if confirmation is not None:
        if lead != mid:
            raise Problem(403, "DENIED")
        if not isinstance(confirmation, dict) or set(confirmation) != {"code", "stamp"}:
            invalid()
        code = confirmation["code"]
        if not isinstance(code, str) or code not in group or group[code] != row["cause"]:
            invalid()
        rule_packs.lock(op.db, firm)
        catalog = rule_packs.catalog(op.ctx)["cause_catalog"]
        if catalog["stamp"] != confirmation["stamp"]:
            raise Problem(412)
        packs = match(catalog["packs"], code)
    if prior and not changed and code == prior["code"] and prior["packs"] == packs:
        return
    snapshot = {
        "id": str(op.event),
        "cause": row["cause"],
        "code": code,
        "case_type": row["case_type"],
        "packs": packs,
        "template": BASE.get(row["case_type"]),
        "impact": impact(op.db, firm, op.cid, mid) if old else None,
        "previous": {k: old[k] for k in ("case_type", "cause")} if old else None,
    }
    op.query(
        """INSERT INTO case_rule_profile(id,firm_id,case_id,actor_id,revision,payload)
        VALUES(:event,:firm,:cid,:mid,:rev,:body)""",
        event=op.event,
        rev=op.case.revision + 1 if op.case else 1,
        body=Jsonb(snapshot),
    )
    op.meta.update(rule_profile=snapshot["id"], pack_count=len(packs))


def for_matrix(op, case_type):
    if not rule_packs.enabled(op.db):
        return None, []
    profile = latest(op.db, op.scope["firm"], op.cid)
    if not profile:
        return None, []
    prompts = []
    for p in profile["packs"]:
        prompts.append(
            {
                "issue": p["issue"],
                "element": p["element"],
                "burden": p["burden"],
                "advice": f"【{p['name']} v{p['version']}】{p['tasks']} 证据核查 · {p['evidence']} 反向核查 · {p['defense']}",
            }
        )
    if not prompts and case_type in BASE and case_type != "民间借贷":
        prompts.append(
            {
                "issue": f"{case_type}的关键事实是否有依据",
                "element": BASE[case_type],
                "burden": "核对各方主张、举证范围与适用法源。",
                "advice": BASE[case_type],
            }
        )
    return profile["id"], prompts
