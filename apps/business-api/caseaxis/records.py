"""案件资料与建案选项。"""

from sqlalchemy import text

from . import case_profiles, cases, rule_packs
from .access import actor, as_id
from .operations import conflict, fields, invalid, string

TYPES = ("民间借贷", "合同纠纷", "劳动争议", "侵权纠纷", "婚姻家庭纠纷")
STAGES = ("诉前咨询", "一审准备", "一审", "二审", "仲裁", "执行")
REQUIRED = ("title", "case_type", "stage")
OPTIONAL = ("cause", "represented_party", "goal")


def candidates(db, firm):
    return db.execute(
        text("""SELECT m.id AS member_id,a.display_name,m.role,m.can_lead
        FROM firm_member m JOIN account a ON a.id=m.account_id
        WHERE m.firm_id=:f AND m.active AND a.active ORDER BY a.display_name,m.id"""),
        {"f": firm},
    ).all()


def options(ctx):
    from . import agent_routes, argument_scope, mining, reasoning, strategy_scope

    params = actor(ctx)
    can = ctx.identity.can_lead
    current = ctx.db.scalars(text("SELECT DISTINCT c.case_type " + cases.SCOPE), params).all()
    people = (
        [
            {"member_id": str(p.member_id), "display_name": p.display_name}
            for p in candidates(ctx.db, params["firm"])
            if p.can_lead
        ]
        if can
        else []
    )
    return {
        "can_create": can,
        **rule_packs.catalog(ctx),
        **({"pack_admin": True} if ctx.identity.role == "律所管理员" and rule_packs.enabled(ctx.db) else {}),
        **({"agent_lab": True} if agent_routes.available(ctx) else {}),
        **({"evidence_mining": True} if can and mining.enabled(ctx.db) else {}),
        **({"case_reasoning": True} if can and reasoning.enabled(ctx.db) else {}),
        **({"case_arguments": True} if can and argument_scope.enabled(ctx.db) else {}),
        **({"strategy_comparison": True} if can and strategy_scope.enabled(ctx.db) else {}),
        "evidence_intake": True,
        "evidence_organization": True,
        "legal_research": bool(
            ctx.db.scalar(text("SELECT to_regclass('public.legal_request') IS NOT NULL"))
        ),
        "retrieval": bool(
            ctx.db.scalar(text("SELECT to_regclass('public.retrieval_window') IS NOT NULL"))
        ),
        "document_parsing": bool(
            ctx.db.scalar(text("SELECT to_regclass(\x27public.parse_input\x27) IS NOT NULL"))
        ),
        "case_types": TYPES,
        "stages": STAGES,
        "filters": sorted(set(TYPES) | set(current)),
        "leads": people,
    }


def check_lead(op, value):
    uid = as_id(value, 400)
    if not op.query(
        """SELECT 1 FROM firm_member f JOIN account a ON f.account_id=a.id
        WHERE f.firm_id=:firm AND f.id=:person AND f.can_lead AND f.active AND a.active""",
        person=uid,
    ).scalar():
        invalid()
    return uid


def values(body, old=None):
    if old is None:
        fields(body, (*REQUIRED, "lead_id"), OPTIONAL + ("confirm_cause",))
        row = {k: None for k in OPTIONAL}
    else:
        fields(body, (), REQUIRED + OPTIONAL + ("confirm_cause",))
        if not body:
            invalid()
        row = {k: old[k] for k in REQUIRED + OPTIONAL}
    for name in REQUIRED + OPTIONAL:
        if name in body:
            value = body[name]
            if name in OPTIONAL and (value is None or isinstance(value, str) and not value.strip()):
                row[name] = None
            else:
                row[name] = string(value, 2000 if name == "goal" else 200)
    if row["case_type"] not in TYPES and (old is None or row["case_type"] != old["case_type"]):
        invalid()
    if row["stage"] not in STAGES and (old is None or row["stage"] != old["stage"]):
        invalid()
    return row


def create(op):
    record = values(op.body)
    lead = check_lead(op, op.body["lead_id"])
    number = op.query("SELECT nextval('case_number')").scalar_one()
    year = op.query(
        "SELECT extract(year FROM now() AT TIME ZONE 'Asia/Shanghai')::int"
    ).scalar_one()
    case_no = f"CA-{year}-{number:04d}"
    op.cid = op.target = op.query(
        """INSERT INTO case_file
      (firm_id,case_no,title,case_type,stage,status,lead_id,cause,represented_party,goal)
      VALUES(:firm,:num,:title,:case_type,:stage,'办理中',:lead,:cause,:represented_party,:goal)
      RETURNING id""",
        **record,
        num=case_no,
        lead=lead,
    ).scalar_one()
    op.query(
        """INSERT INTO case_member(firm_id,case_id,membership_id,is_lead,case_role)
      VALUES(:firm,:cid,:lead,true,'lead')""",
        lead=lead,
    )
    case_profiles.bind(op, record, lead)
    op.meta.update(after=1, lead_id=str(lead))
    return {"id": str(op.cid), "case_no": case_no, "status": "办理中", "revision": 1}


def recycle(op):
    fields(op.body, ("case_no",))
    number = op.query("SELECT case_no FROM case_file WHERE id=:cid AND firm_id=:firm").scalar_one()
    if op.body["case_no"] != number:
        invalid()
    trash = op.action == "case_trash"
    if op.case.trashed == trash:
        conflict()
    return {"id": str(op.cid), "trashed": trash}


def edit(op):
    old = op.query("SELECT * FROM case_file WHERE id=:cid AND firm_id=:firm").mappings().one()
    record = values(op.body, old)
    if record["case_type"] != old["case_type"] and "cause" not in op.body:
        record["cause"] = None
    case_profiles.bind(op, record, old["lead_id"], old)
    op.meta["fields"] = [k for k, v in record.items() if v != old[k]]
    op.query(
        """UPDATE case_file SET title=:title,case_type=:case_type,stage=:stage,
        cause=:cause,represented_party=:represented_party,goal=:goal
        WHERE id=:cid AND firm_id=:firm""",
        **record,
    )
    return {"id": str(op.cid)}
