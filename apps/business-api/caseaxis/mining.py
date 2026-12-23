"""日常案件的挖掘计划与主办操作。写回执只保存编号和版本。"""

from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import evidence_graph
from . import mining_engine as engine
from .access import as_id, manage
from .operations import conflict, digest, fields, invalid, string
from .protocol import Problem

LIMIT = 8


def enabled(db):
    return bool(db.scalar(text("SELECT to_regclass('public.mining_run') IS NOT NULL")))


def fact_link_enabled(db):
    return bool(db.scalar(text("SELECT to_regclass('public.mining_fact_link') IS NOT NULL")))


def snapshot(op):
    graph = evidence_graph.build(op)
    sources = graph["sources"][: engine.MAX_SOURCES]
    plan = {
        "version": digest(["mining.v1", graph["version"], op.case.revision]),
        "sources": sources,
        "eligible": graph["eligible"],
        "omitted": graph["eligible"] - len(sources),
        "limit": LIMIT,
    }
    # 关系分支也不得接收超出确认上限的原文、节点或事实。
    allowed = {s["id"] for s in sources}
    edges = [e for e in graph["edges"] if set(e["sources"]) <= allowed]
    return plan, {"edges": edges}


def bind_sources(op, plan):
    op.allowed({s["item_id"] for s in plan["sources"]})


def authorize(op):
    if not enabled(op.db):
        raise Problem(404)
    manage(op.case)


def owned(op, ident):
    row = op.query(
        """SELECT * FROM mining_run WHERE firm_id=:firm AND case_id=:cid
        AND owner_id=:viewer AND id=:r FOR UPDATE""",
        r=ident,
    ).one_or_none()
    if not row:
        raise Problem(404)
    return row


def stop(db, run_id, state):
    db.execute(
        text("""UPDATE mining_branch SET status='CANCELLED',finished_at=now(),lease=NULL
        WHERE run_id=:id AND status IN ('QUEUED','RUNNING')"""),
        {"id": run_id},
    )
    db.execute(
        text("""UPDATE mining_run SET state=:state,revision=revision+1
        WHERE id=:id"""),
        {"state": state, "id": run_id},
    )


def detail(op, row, version):
    result = {
        "id": str(row.id),
        "revision": row.revision,
        "state": row.state,
        "created_at": row.created_at.isoformat(),
        "used": 0,
        "limit": LIMIT,
        "branches": [],
        "suggestions": [],
        "question": "",
        "mode": row.mode,
        "batch_id": None,
        "decision": None,
        "omitted": row.omitted,
    }
    if row.version != version or row.state == "STALE":
        return result | {"state": "STALE"}
    result.update(
        question=row.question,
        suggestions=row.suggestions,
        decision=row.decision,
        batch_id=str(row.batch_id) if row.batch_id else None,
    )
    opinions = {}
    links = {}
    if fact_link_enabled(op.db):
        result["fact_link"] = True
        links = {
            (r.branch_id, r.position): str(r.prop_id)
            for r in op.query(
                """SELECT l.branch_id,l.position,l.prop_id FROM mining_fact_link l
                JOIN mining_branch b ON b.id=l.branch_id
                WHERE b.run_id=:r AND l.firm_id=:firm AND l.case_id=:cid""",
                r=row.id,
            )
            if str(r.prop_id) in op.rows
        }
    for review in op.query(
        """SELECT DISTINCT ON (v.branch_id,v.position) v.*
        FROM mining_review v JOIN mining_branch b ON b.id=v.branch_id
        WHERE b.run_id=:r AND v.owner_id=:viewer AND v.case_id=:cid AND v.firm_id=:firm
        ORDER BY v.branch_id,v.position,v.revision DESC""",
        r=row.id,
    ):
        opinions[review.branch_id, review.position] = {
            "decision": review.decision,
            "reason": review.reason,
            "at": review.created_at.isoformat(),
        }
    for b in op.query(
        """SELECT * FROM mining_branch WHERE run_id=:r
        AND case_id=:cid AND firm_id=:firm ORDER BY phase,skill""",
        r=row.id,
    ):
        item = b.result or {}
        result["used"] += int(b.started_at is not None)
        result["branches"].append(
            {
                "id": str(b.id),
                "skill": b.skill,
                "phase": b.phase,
                "status": b.status,
                "covered": item.get("covered", []),
                "uncovered": item.get(
                    "uncovered", row.source_ids if b.status == "CANCELLED" else []
                ),
                "engine": item.get("engine", ""),
                "reason": item.get("reason", ""),
                "started_at": b.started_at.isoformat() if b.started_at else None,
                "finished_at": b.finished_at.isoformat() if b.finished_at else None,
                "attempts": b.attempts,
                "findings": [
                    f | {"review": opinions.get((b.id, i)), "proposition": links.get((b.id, i))}
                    for i, f in enumerate(item.get("findings", []))
                ],
            }
        )
    return result


def mining_view(op, key, body):
    authorize(op)
    plan, _ = snapshot(op)
    plan["model_available"] = engine.model_available()
    history = [
        {
            "id": str(row.id),
            "created_at": row.created_at.isoformat(),
            "state": row.state if row.version == plan["version"] else "STALE",
        }
        for row in op.query("""SELECT id,state,version,created_at FROM mining_run
        WHERE firm_id=:firm AND case_id=:cid AND owner_id=:viewer
        ORDER BY created_at DESC,id LIMIT 50""")
    ]
    ident = key or (history[0]["id"] if history else None)
    run = detail(op, owned(op, as_id(ident)), plan["version"]) if ident else None
    return {"plan": plan, "history": history, "run": run}


def enqueue(op, run_id, phase, skills):
    for skill in skills:
        op.query(
            """INSERT INTO mining_branch(firm_id,case_id,run_id,phase,skill)
            VALUES(:firm,:cid,:r,:phase,:skill)""",
            r=run_id,
            phase=phase,
            skill=skill,
        )


def mining_start(op, key, body):
    authorize(op)
    fields(body, ("question", "version", "mode"))
    question = string(body["question"], engine.MAX_QUESTION)
    if body["mode"] not in ("rules", "bge"):
        invalid()
    if body["mode"] == "bge" and not engine.model_available():
        raise Problem(503)
    plan, _ = snapshot(op)
    if body["version"] != plan["version"]:
        raise Problem(412)
    if not plan["sources"]:
        raise Problem(422, "BAD_REFERENCE")
    bind_sources(op, plan)
    for old in op.query("""SELECT id,version FROM mining_run WHERE firm_id=:firm AND case_id=:cid
            AND owner_id=:viewer AND state IN ('RUNNING','WAITING') FOR UPDATE"""):
        if old.version == plan["version"]:
            conflict()
        stop(op.db, old.id, "STALE")
    run_id = op.query(
        """INSERT INTO mining_run
        (firm_id,case_id,owner_id,question,mode,version,source_ids,omitted)
        VALUES(:firm,:cid,:viewer,:q,:mode,:version,:sources,:omitted) RETURNING id""",
        q=question,
        mode=body["mode"],
        version=plan["version"],
        sources=Jsonb([s["id"] for s in plan["sources"]]),
        omitted=plan["omitted"],
    ).scalar_one()
    enqueue(op, run_id, "INITIAL", engine.SKILLS)
    op.meta.update(mode=body["mode"], count=len(plan["sources"]), omitted=plan["omitted"])
    return {"id": str(run_id), "revision": 1}


def current(op, key):
    authorize(op)
    row = owned(op, as_id(key))
    op.match(row.revision)
    plan, _ = snapshot(op)
    if row.state == "STALE" or row.version != plan["version"]:
        raise Problem(412)
    bind_sources(op, plan)
    return row


def receipt(row):
    return {"id": str(row.id), "revision": row.revision + 1}


def mining_cancel(op, key, body):
    fields(body, ())
    row = current(op, key)
    if row.state not in ("RUNNING", "WAITING"):
        conflict()
    stop(op.db, row.id, "CANCELLED")
    return receipt(row)


def mining_decision(op, key, body):
    fields(body, ("choice",))
    row = current(op, key)
    choice = body["choice"]
    if choice not in ("approve", "skip"):
        invalid()
    if row.state != "WAITING" or not row.suggestions or row.decision:
        conflict()
    batch = uuid4() if choice == "approve" else None
    if batch:
        skills = sorted({s["skill"] for s in row.suggestions})
        if not skills or len(skills) + len(engine.SKILLS) > LIMIT:
            conflict()
        enqueue(op, row.id, "SPECIAL", skills)
    op.query(
        """UPDATE mining_run SET revision=revision+1, decision=:d, batch_id=:bid,
        state=:state, deadline=now()+interval '5 minutes' WHERE id=:target""",
        d=choice,
        bid=batch,
        state="RUNNING" if batch else "REVIEW",
    )
    op.meta.update(decision=choice)
    return receipt(row)


def review_target(op, key, body):
    row = current(op, key)
    if row.state != "REVIEW":
        conflict()
    branch = op.query(
        """SELECT id,result,skill,phase FROM mining_branch WHERE id=:b AND run_id=:target
        AND firm_id=:firm AND case_id=:cid AND status IN ('FOUND','PARTIAL')""",
        b=as_id(body["branch_id"]),
    ).one_or_none()
    if not branch:
        raise Problem(404)
    pos = body["index"]
    if type(pos) is not int or not 0 <= pos < len(branch.result["findings"]):
        invalid()
    return row, branch, pos


def mining_review(op, key, body):
    fields(body, ("branch_id", "index", "decision", "reason"))
    row, branch, pos = review_target(op, key, body)
    decision = body["decision"]
    if decision not in ("采纳", "驳回", "退回"):
        invalid()
    op.query(
        """INSERT INTO mining_review(firm_id,case_id,owner_id,branch_id,position,
        decision,reason,revision) VALUES(:firm,:cid,:viewer,:b,:p,:d,:reason,:rev)""",
        b=branch.id,
        p=pos,
        d=decision,
        reason=string(body["reason"], 300),
        rev=row.revision + 1,
    )
    op.query("UPDATE mining_run SET revision=revision+1 WHERE id=:target")
    op.meta.update(position=pos, decision=decision, branch=str(branch.id))
    return receipt(row)


def mining_fact(op, key, body):
    """另行送核。引用位置与摘录取自已采纳发现，客户端只选条目和拟定用途。"""
    from . import ledger, library
    from .organization import check

    if not fact_link_enabled(op.db):
        raise Problem(404)
    fields(body, ("branch_id", "index", "statement", "sources"), ("subject", "event"))
    row, branch, pos = review_target(op, key, body)
    review = op.query(
        """SELECT id,decision FROM mining_review WHERE firm_id=:firm AND case_id=:cid
        AND owner_id=:viewer AND branch_id=:b AND position=:p ORDER BY revision DESC LIMIT 1""",
        b=branch.id,
        p=pos,
    ).one_or_none()
    if not review or review.decision != "采纳":
        conflict()
    refs = branch.result["findings"][pos]["refs"]
    choices = body["sources"]
    check(refs and isinstance(choices, list) and len(choices) == len(refs))
    prop = None
    uses = []
    for citation, choice in zip(refs, choices, strict=True):
        check(isinstance(choice, dict))
        fields(choice, ("ref", "direction"))
        rec, part = library.reference(op, choice["ref"])
        op.allowed(rec["items"], "verify_fact")
        unit = op.find(citation["id"], "unit", fresh=True)
        quote = citation["quote"]
        check(
            rec["state"] == "已确认"
            and unit["id"] in row.source_ids
            and part["unit_id"] == unit["id"]
            and part["quote"] == unit["quote"]
            and quote.strip()
            and quote in part["quote"]
        )
        start = part["quote"].index(quote)
        basis = {
            **choice,
            "start": start,
            "end": start + len(quote),
            "purpose": "核对本条原文与待证事项的关系",
        }
        if prop is None:
            prop = ledger.propose(
                op,
                None,
                {
                    **basis,
                    "question": row.question,
                    "subject": body.get("subject"),
                    "event": body.get("event"),
                },
                origin={
                    "method": "MINING",
                    "topic": "证据挖掘 · " + branch.skill,
                    "gap": "仅为送核线索，请核对完整原文和逐条用途",
                },
            )
            use_id = prop["use"]
        else:
            use_id = ledger.add_basis(op, prop["id"], prop["items"], basis, rec, part)["id"]
        prop["items"] = prop.get("items", []) + rec["items"]
        uses.append({"id": use_id, "items": rec["items"]})
    candidate = ledger.store_fact(op, prop, body, "候选", uses, origin="MINING")
    op.insert(
        "mining_fact_link",
        review_id=review.id,
        branch_id=branch.id,
        position=pos,
        prop_id=prop["id"],
        fact_id=candidate["id"],
    )
    op.query("UPDATE mining_run SET revision=revision+1 WHERE id=:target")
    op.meta.update(position=pos, branch=str(branch.id), review=str(review.id), fact=candidate["id"])
    return {"id": prop["id"], "revision": row.revision + 1}
