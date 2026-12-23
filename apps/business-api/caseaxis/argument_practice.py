"""在主办当前授权范围内独立保存模拟开庭。律师发言不进入日常论证记录。"""

import os
from datetime import timedelta

from psycopg.types.json import Jsonb

from . import ai, ai_billing, argument_pipeline, arguments
from . import argument_roles as roles
from . import argument_scope as scope
from .operations import conflict, digest, fields, string
from .organization import check
from .protocol import Problem

ANSWERS = {
    "answer": "support",
    "clarify": "unable",
    "defer": "gap",
    "outside": "unable",
    "revise": "support",
}
TERMINAL = ("ENDED", "REVIEWED", "CANCELLED", "FAILED", "STALE")


def allowed(op):
    return (
        os.getenv("CASEAXIS_HEARING") == "1"
        and scope.standard()
        and f"{op.cid}/{op.viewer}" in os.getenv("CASEAXIS_HEARING_GRANTS", "").split()
    )


def sessions(op, source):
    return list(
        op.query(
            """SELECT r.*,h.id AS session,h.payload AS setup,r.deadline<=now() AS expired
      FROM argument_run r JOIN hearing_session h ON h.run_id=r.id AND h.purpose=r.purpose
      WHERE r.owner_id=:viewer AND r.case_id=:cid AND r.firm_id=:firm AND r.issue_key=:issue
      AND r.purpose='PRACTICE' ORDER BY r.created_at DESC""",
            issue=source.issue_key,
        )
    )


def turns(op, session):
    return list(
        op.query(
            """SELECT * FROM hearing_turn WHERE session_id=:session AND case_id=:cid
        AND firm_id=:firm ORDER BY seq""",
            session=session,
        )
    )


def history(op, source, plan):
    route = roles.practice_route()
    items = []
    for run in sessions(op, source):
        prior = scope.load_plan(op, run.plan_id)
        same = prior.fingerprint == plan.fingerprint and scope.valid(op, prior)
        transcript = []
        visible = same or (
            run.state in TERMINAL and argument_pipeline.comparable(prior.scope, plan.scope)
        )
        current = {(s["kind"], s["id"]): s["alias"] for s in plan.scope["sources"]}
        mapped = {s["alias"]: current.get((s["kind"], s["id"])) for s in prior.scope["sources"]}
        if visible:
            for t in turns(op, run.session):
                record = t.payload.get("record", {})
                if t.kind == "precheck" and run.state != "REVIEWED":
                    continue
                transcript.append(
                    {
                        "seq": t.seq,
                        "role": t.role,
                        "kind": t.kind,
                        "text": t.body,
                        "refs": [
                            mapped[r["alias"]]
                            for r in record.get("refs", [])
                            if mapped.get(r["alias"])
                        ],
                        "dimension": record.get("dimension"),
                        "status": record.get("status"),
                        "reason": record.get("reason"),
                        "repair": record.get("repair"),
                        "risk": record.get("risk"),
                        "purpose": t.payload.get("purpose"),
                        "question": str(t.question_id) if t.question_id else None,
                    }
                )
        used = op.query(
            """SELECT count(*) FROM invocation_log WHERE run_id=:ai""", ai=run.ai_run_id
        ).scalar_one()
        items.append(
            {
                "id": str(run.id),
                "state": run.state,
                "revision": run.revision,
                "deadline": run.deadline.isoformat(),
                "expired": run.expired,
                "round": run.round,
                "limit": run.setup["limit"],
                "calls": used,
                "hidden": not visible,
                "current": same,
                "uncovered": run.coverage.get("uncovered", []),
                "turns": transcript,
                "reason": run.stop_reason,
                "created_at": run.created_at.isoformat(),
            }
        )
    return {
        "materials": {
            r["alias"]: r["support"] + r["counter"] + r["facts"] + r["laws"]
            for r in plan.scope["rows"]
        },
        "ready": bool(route),
        "binding": route["binding"] if route else None,
        "model": route["model"] if route else None,
        "items": items,
    }


def append(op, session, kind, body, *, role="lawyer", question=None, prior=None, **payload):
    seq = op.query(
        "SELECT coalesce(max(seq),0)+1 FROM hearing_turn WHERE session_id=:session", session=session
    ).scalar_one()
    return op.insert(
        "hearing_turn",
        session_id=session,
        seq=seq,
        role=role,
        kind=kind,
        body=body,
        question_id=question,
        previous_id=prior,
        payload=Jsonb(payload),
    )


def refs(scope_data, aliases):
    check(
        type(aliases) is list
        and 0 < len(aliases) <= 100
        and all(type(k) is str for k in aliases)
        and len(set(aliases)) == len(aliases)
    )
    selected = [
        s for s in scope_data["sources"] if s["alias"] in aliases and s["kind"] != "element"
    ]
    check(len(selected) == len(aliases) and all(len(s["text"]) <= 4000 for s in selected))
    return [
        {
            "alias": s["alias"],
            "use": s["kind"],
            "quote": s["text"],
            "version": s["version"],
            "start": 0,
            "end": len(s["text"]),
        }
        for s in selected
    ]


def start(op, source, plan, b):
    fields(
        b, ("action", "confirmed", "binding", "limit", "statement", "purpose", "element", "refs")
    )
    check(b["confirmed"] is True and type(b["limit"]) is int and b["limit"] in (1, 2))
    route = roles.practice_route()
    if not route or route["binding"] != b["binding"] or plan.scope["blockers"]:
        raise Problem(412)
    chosen = next((r for r in plan.scope["rows"] if r["alias"] == b["element"]), None)
    check(chosen is not None)
    references = refs(plan.scope, b["refs"])
    check(
        all(
            r["alias"] in chosen["support"] + chosen["counter"] + chosen["laws"] + chosen["facts"]
            for r in references
        )
    )
    statement = string(b["statement"], 2000)
    purpose = string(b["purpose"], 1000)
    prior = sessions(op, source)
    for old in prior:
        if old.state not in TERMINAL:
            if old.state not in ("WAITING_USER", "PAUSED", "BLOCKED") or (
                not old.expired and scope.valid(op, scope.load_plan(op, old.plan_id))
            ):
                conflict()
            update(op, old, "ENDED", "expired")
    expires = op.now + timedelta(minutes=30)
    phases = ["preread", "challenge"] + (["followup"] if b["limit"] == 2 else []) + ["review"]
    payload = {
        "request": plan.payload["request"],
        "route": route,
        "phases": phases,
        "source": str(source.id),
        "limit": b["limit"],
        "blockers": [],
        "prompt_versions": {p: roles.version(p, "practice") for p in phases},
    }
    plan_id = op.insert(
        "argument_plan",
        owner_id=op.viewer,
        snapshot_id=source.snapshot_id,
        mode="practice",
        digest=digest([payload, plan.fingerprint]),
        expires_at=expires,
        payload=Jsonb(payload),
        quote=Jsonb({"amount": scope.ZERO, "currency": "CNY", "steps": phases}),
    )
    task = op.query(
        """INSERT INTO ai_run(firm_id,case_id,member_id,actor_id,input_version,
        total,state,purpose,expires_at) VALUES(:firm,:cid,:viewer,:mid,1,:n,'PENDING','PRACTICE',:expires)
        RETURNING *""",
        n=len(phases),
        expires=expires,
    ).one()
    op.target = op.insert(
        "argument_run",
        plan_id=plan_id,
        snapshot_id=source.snapshot_id,
        owner_id=op.viewer,
        issue_key=source.issue_key,
        ai_run_id=task.id,
        purpose="PRACTICE",
        mode="practice",
        state="QUEUED",
        deadline=expires,
        coverage=Jsonb({"uncovered": []}),
        parent_run_id=prior[0].id if prior else None,
    )
    session = op.insert(
        "hearing_session",
        run_id=op.target,
        payload=Jsonb({"limit": b["limit"], "source": str(source.id)}),
    )
    claim = {
        "kind": "claim",
        "key": "P01",
        "text": statement,
        "refs": references,
        "element": chosen["alias"],
        "burden": chosen["burden"],
        "condition": purpose,
        "alternative": "演练陈述，须另行核实",
        "gap": chosen["gap"] or "待核",
    }
    append(op, session, "statement", statement, record=claim, purpose=purpose)
    arguments.create_steps(op, scope.load_plan(op, plan_id), task, route, phases)
    return arguments.event(
        op, op.query("SELECT * FROM argument_run WHERE id=:target").one(), "practice_start"
    )


def update(op, row, state, action):
    if state == "ENDED":
        op.query(
            """UPDATE work_unit SET state='CANCELLED' WHERE run_id=:ai
            AND state IN ('QUEUED','RUNNING','WAITING')""",
            ai=row.ai_run_id,
        )
        op.query(
            """UPDATE ai_outbox SET state='cancelled' WHERE unit_id IN (SELECT id FROM work_unit WHERE run_id=:ai) AND state='ready'""",
            ai=row.ai_run_id,
        )
        ai_billing.adjust(op.db, ai.run_row(op.db, row.ai_run_id), "cancel", "release")
    saved = op.query(
        """UPDATE argument_run SET revision=revision+1,state=:s WHERE id=:rid
        AND revision=:rev AND purpose='PRACTICE' RETURNING *""",
        rid=row.id,
        rev=row.revision,
        s=state,
    ).first()
    if not saved:
        raise Problem(412)
    ai.change(op.db, row.ai_run_id, state)
    return arguments.event(op, saved, action)


def queue(op, row, phase):
    if not op.query(
        """UPDATE work_unit SET state='QUEUED' WHERE run_id=:ai
        AND stage=:phase AND state='WAITING'""",
        ai=row.ai_run_id,
        phase=phase,
    ).rowcount:
        conflict()
    ai.enqueue(op.db, row.ai_run_id)


def argument_practice(op, key, b):
    if not allowed(op):
        raise Problem(404)
    source = arguments.run(op)
    op.match(source.revision)
    plan = scope.load_plan(op, source.plan_id)
    if not scope.valid(op, plan):
        raise Problem(412)
    action = b.get("action")
    check(type(action) is str)
    if action == "start":
        return start(op, source, plan, b)
    fields(b, ("action", "session", "revision"), ("text", "refs", "confirmed"))
    row = next((s for s in sessions(op, source) if str(s.id) == b["session"]), None)
    if not row:
        raise Problem(404)
    if type(b["revision"]) is not int or row.revision != b["revision"]:
        raise Problem(412)
    op.target = row.id
    if action == "end" and row.state not in (*TERMINAL, "PENDING_COST"):
        return update(op, row, "ENDED", action)
    practice = scope.load_plan(op, row.plan_id)
    if practice.fingerprint != plan.fingerprint or not scope.valid(op, practice):
        raise Problem(412)
    transcript = turns(op, row.session)
    if action == "object" and row.state == "REVIEWED":
        append(op, row.session, action, string(b.get("text"), 2000))
        return update(op, row, row.state, action)
    if row.expired or row.state not in ("WAITING_USER", "PAUSED"):
        conflict()
    if row.state == "PAUSED":
        check(action == "resume")
        return update(op, row, "WAITING_USER", action)
    if action == "pause":
        return update(op, row, "PAUSED", action)
    questions = [t for t in transcript if t.kind == "challenge"]
    question = questions[-1] if questions else None
    answers = [t for t in transcript if question and t.question_id == question.id]
    if action in ANSWERS:
        check(question is not None and (action == "revise") == bool(answers))
        text = string(b.get("text"), 2000)
        references = refs(plan.scope, b["refs"]) if b.get("refs") else []
        check(bool(references) or action not in ("answer", "revise"))
        record = {
            "kind": "response",
            "key": f"R{row.round:02}",
            "target": question.payload["record"]["key"],
            "choice": ANSWERS[action],
            "text": text,
            "refs": references,
        }
        append(
            op,
            row.session,
            action,
            text,
            question=question.id,
            prior=answers[-1].id if answers else None,
            record=record,
        )
        return update(op, row, row.state, action)
    check(action in ("followup", "review") and b.get("confirmed") is True)
    if practice.payload["route"] != roles.practice_route():
        raise Problem(412)
    if action == "followup":
        check(
            row.round == 1
            and not any(t.kind == "no_followup" for t in transcript)
            and row.setup["limit"] == 2
            and answers
            and answers[-1].kind in ("clarify", "defer")
        )
    elif question and not answers:
        append(
            op,
            row.session,
            "unanswered",
            "本轮未答",
            role="system",
            question=question.id,
            record={
                "kind": "response",
                "key": f"R{row.round:02}",
                "target": question.payload["record"]["key"],
                "choice": "unable",
                "text": "本轮未答",
                "refs": [],
            },
        )
    queue(op, row, action)
    return update(op, row, "QUEUED", action)


def packet(op, row, plan):
    if not allowed(op):
        raise Problem(404)
    ctx = scope.context(plan.scope)
    ctx["practice"] = True
    if row.phase != "preread":
        session = op.query(
            "SELECT id FROM hearing_session WHERE run_id=:rid", rid=row.id
        ).scalar_one()
        current = {}
        for t in turns(op, session):
            if t.kind == "precheck" and row.phase != "review":
                continue
            record = t.payload.get("record")
            if record:
                current[record["key"]] = record
        ctx["parts"] = list(current.values())
    return roles.prepare(row.step, plan.fingerprint, row.phase, ctx)


def store(op, row, out):
    session = op.query("SELECT id FROM hearing_session WHERE run_id=:rid", rid=row.id).scalar_one()
    for part in out["records"]:
        append(
            op,
            session,
            part["kind"],
            part["text"],
            role="C19" if part["kind"] == "challenge" else "C20",
            record=part,
        )
    if row.phase == "preread":
        queue(op, row, "challenge")
        return "QUEUED"
    if row.phase == "review":
        return "REVIEWED"
    if out["records"]:
        op.query("UPDATE argument_run SET round=round+1 WHERE id=:rid", rid=row.id)
    else:
        append(op, session, "no_followup", "本次没有新的有效问题。", role="system")
    return "WAITING_USER"
