"""法律论证的案内接口。权限和幂等由 Workspace 在案件锁内统一处理。"""

from datetime import timedelta

from psycopg.types.json import Jsonb

from . import ai, ai_billing, argument_checks, argument_roles
from . import argument_pipeline as pipeline
from . import argument_scope as scope
from .access import as_id
from .operations import conflict, digest, fields, invalid, string
from .protocol import Problem

OWNED = "firm_id=:firm AND case_id=:cid AND owner_id=:viewer"
ACTIVE = ("RUNNING", "QUEUED", "PAUSED")


def argument_options(op, key, body):
    current = scope.board(op)
    drafts = []
    for row in op.query(f"""SELECT * FROM argument_draft WHERE {OWNED}
                            ORDER BY created_at DESC,id LIMIT 20"""):
        plan = scope.load_plan(op, row.plan_id)
        stale = not scope.valid(op, plan, current)
        drafts.append(
            dict(
                id=str(row.id),
                plan_id=str(plan.id),
                created_at=row.created_at.isoformat(),
                stale=stale,
                text="" if stale else row.body,
                **{k: plan.scope[k] for k in ("issue", "row_ids", "side", "opponent")},
            )
        )
    route = scope.local_route()
    return dict(
        current[0],
        standard=scope.standard(),
        limited=scope.limited(),
        drafts=drafts,
        runs=history(op, current)["items"],
        route_id=route["route_id"] if route else None,
        blockers=[] if route else ["生成模型未就绪，当前仅支持人工起稿"],
    )


def history(op, current):
    params = dict(op.ctx.request.query_params)
    fields(params, (), ("mode", "issue_key", "state", "cursor", "limit"))
    try:
        offset, size = int(params.pop("cursor", "0")), int(params.pop("limit", "20"))
        if not 0 <= offset <= 1000000 or not 1 <= size <= 100:
            invalid()
    except ValueError:
        invalid()
    if "issue_key" in params:
        params["issue_key"] = as_id(params["issue_key"], 400)
    clause = OWNED + " AND purpose='ARGUMENT'" + "".join(f" AND {k}=:{k}" for k in params)
    total = op.query("SELECT count(*) FROM argument_run WHERE " + clause, **params).scalar_one()
    results = []
    for row in op.query(
        f"""SELECT * FROM argument_run WHERE {clause}
        ORDER BY created_at DESC,id DESC LIMIT :n OFFSET :offset""",
        n=size,
        offset=offset,
        **params,
    ):
        plan = scope.load_plan(op, row.plan_id)
        results.append(summary(row, plan, not scope.valid(op, plan, current)))
    return {
        "items": results,
        "total": total,
        "next_cursor": str(offset + size) if offset + size < total else None,
    }


def argument_history(op, key, body):
    return history(op, scope.board(op))


def summary(row, plan, stale):
    return {
        "id": str(row.id),
        "issue_key": str(row.issue_key),
        "issue": plan.scope["issue"],
        "mode": row.mode,
        "side": plan.scope["side"],
        "opponent": plan.scope["opponent"],
        "row_ids": plan.scope["row_ids"],
        "state": row.state,
        "revision": row.revision,
        "stale": stale,
        "parent_run_id": str(row.parent_run_id) if row.parent_run_id else None,
        "created_at": row.created_at.isoformat(),
    }


def run(op):
    row = op.query(f"""SELECT *, deadline<=now() AS expired FROM argument_run
        WHERE {OWNED} AND id=:target AND purpose='ARGUMENT' FOR UPDATE""").first()
    if not row:
        raise Problem(404)
    return row


def actions(row, stale):
    if row.state in ("BLOCKED", "AWAITING_REVIEW", "PENDING_COST") or (
        row.state in ACTIVE and (stale or row.expired)
    ):
        return ["cancel"]
    if row.state == "PAUSED":
        return ["resume", "cancel"]
    return ["pause", "cancel"] if row.state in ACTIVE else []


def argument_detail(op, key, body):
    from . import strategy_scope

    row = run(op)
    plan = scope.load_plan(op, row.plan_id)
    stale = not scope.valid(op, plan)
    params = dict(op.ctx.request.query_params)
    fields(params, (), ("after_seq",))
    try:
        after = int(params.get("after_seq", "0"))
        if not 0 <= after <= row.revision:
            invalid()
    except ValueError:
        invalid()
    events = [
        dict(r._mapping)
        for r in op.query(
            """SELECT seq,action,state FROM argument_event
        WHERE run_id=:target AND seq>:after ORDER BY seq""",
            after=after,
        )
    ]
    report = {
        "parts": [],
        "checks": [],
        "issues": [],
        "history": [],
        "preread": [],
        "review_current": False,
        "can_approve": False,
        "can_reserve": False,
        "can_decide": False,
        "can_revise": False,
        "blockers": [],
        "transfers": [],
        "targets": [],
        "people": [],
        "decision": None,
        "review_set": None,
        "content_digest": None,
        "matrix_version": None,
    }
    if not stale:
        report.update(pipeline.view(op, row))
        from . import argument_practice as practice

        if practice.allowed(op):
            report["practice"] = practice.history(op, row, plan)
        if scope.limited() and row.parent_run_id:
            report["comparison"] = pipeline.compare(op, row, plan, report)
        if "review" in plan.payload["phases"]:
            from . import argument_decisions

            report.update(argument_decisions.status(op, row, plan, report))
    steps = [
        dict(s._mapping)
        for s in op.query("""SELECT s.skill,s.phase,s.round,u.state
        FROM argument_step s JOIN work_unit u ON s.work_unit_id=u.id WHERE s.run_id=:target
        ORDER BY u.shard""")
    ]
    usage = {
        r.meter: int(r.qty)
        for r in op.query(
            """SELECT meter,sum(quantity) qty FROM usage_entry
        WHERE event='usage' AND run_id=:ai GROUP BY meter""",
            ai=row.ai_run_id,
        )
    }
    costs = op.query(
        """SELECT a.ceiling,a.reserved,a.settled,coalesce(sum(h.pending),0) AS pending
        FROM budget_account a LEFT JOIN budget_hold h ON h.account_id=a.id AND h.run_id=a.run_id
        WHERE a.run_id=:ai AND a.level='task' AND a.case_id=:cid AND a.firm_id=:firm
        GROUP BY a.id""",
        ai=row.ai_run_id,
    ).one()
    return dict(
        summary(row, plan, stale),
        strategy_available=bool(
            not stale and report["review_current"]
            and row.state in ("RESERVED", "APPROVED") and strategy_scope.enabled(op.db)
        ),
        actions=actions(row, stale),
        round=row.round,
        directions=pipeline.directions(report["parts"], row.coverage.get("directions", {}))
        if row.mode == "limited" and not stale
        else [],
        stop_reason=row.stop_reason,
        events=events,
        steps=steps,
        **report,
        sources=[] if stale else scope.public_sources(plan.scope),
        differences=[] if stale else argument_checks.differences(plan.scope),
        uncovered=["依据已变更，须重新预检"]
        if stale
        else plan.scope["uncovered"] + row.coverage.get("uncovered", []),
        actual_statements=[] if stale else plan.scope["actual_statements"],
        review_status="current"
        if report["review_current"]
        else "historical"
        if report.get("review_set")
        else "not_run",
        costs={
            "cap": format(costs.ceiling, ".6f"),
            "reserved": format(costs.reserved, ".6f"),
            "pending": format(costs.pending, ".6f"),
            "settled": format(costs.settled, ".6f"),
            "usage": usage,
        },
    )


def argument_source(op, key, body):
    plan = scope.load_plan(op, run(op).plan_id)
    if not scope.valid(op, plan):
        raise Problem(412)
    for src in scope.public_sources(plan.scope):
        if src["alias"] == op.ctx.request.path_params["alias"]:
            op.meta["alias"] = src["alias"]
            return src
    raise Problem(404)


def event(op, row, action, reason=None):
    op.insert(
        "argument_event",
        run_id=row.id,
        seq=row.revision,
        action=action,
        state=row.state,
        reason=reason,
        actor_id=op.viewer,
        request_id=op.ctx.rid,
    )
    return {"id": str(row.id), "revision": row.revision, "state": row.state, "seq": row.revision}


def argument_start(op, key, b):
    fields(b, ("plan_id", "digest", "confirmed"))
    if b["confirmed"] is not True:
        invalid()
    plan = scope.validate_plan(op, b, automatic=True)
    route = plan.payload["route"]
    deadline = op.query("SELECT now()").scalar_one() + timedelta(
        minutes=20 if plan.mode == "limited" else 15
    )
    phases = plan.payload["phases"]
    parent = scope.parent_run(op, plan.payload["request"], plan.scope)
    if parent and parent.state in ("AWAITING_REVIEW", "BLOCKED"):
        old = op.query(
            """UPDATE argument_run SET state='STALE',revision=revision+1,
             stop_reason='关联依据已更新，按新范围另行复查' WHERE id=:p RETURNING *""",
            p=parent.id,
        ).one()
        event(op, old, "superseded")
        ai.change(op.db, old.ai_run_id, "STALE")
    task = op.query(
        """INSERT INTO ai_run(firm_id,case_id,member_id,actor_id,input_version,
          total,state,purpose,expires_at) VALUES(:firm,:cid,:viewer,:mid,1,:n,'PENDING','ARGUMENT',:expires)
          RETURNING *""",
        expires=deadline,
        n=len(phases),
    ).one()
    op.target = op.insert(
        "argument_run",
        plan_id=plan.id,
        snapshot_id=plan.snapshot_id,
        owner_id=op.viewer,
        issue_key=plan.issue_key,
        ai_run_id=task.id,
        purpose="ARGUMENT",
        parent_run_id=parent.id if parent else None,
        mode=plan.mode,
        state="QUEUED",
        deadline=deadline,
        coverage=Jsonb(
            {"uncovered": [] if "review" in phases else ["反方质疑、逐项回应与中立审查尚未执行"]}
        ),
    )
    create_steps(op, plan, task, route, phases)
    return event(op, run(op), "start")


def create_steps(op, plan, task, route, phases):
    binding = {"model": route["model"], "v": route["version"]}
    op.query(
        """INSERT INTO component_version(model,version,environment,tariff)
         VALUES(:model,:v,'argument-local',:tariff) ON CONFLICT DO NOTHING""",
        **binding,
        tariff=Jsonb({"input_tokens": "0", "output_tokens": "0"}),
    )
    component = op.query(
        """SELECT * FROM component_version WHERE model=:model AND version=:v
         AND environment='argument-local'""",
        **binding,
    ).one()
    if component.tariff != {"input_tokens": "0", "output_tokens": "0"}:
        raise Problem(409, "BUDGET_BLOCKED")
    units = {}
    for shard, phase in enumerate(phases):
        initial = phase in ("draft", "preread")
        unit = op.query(
            """INSERT INTO work_unit(run_id,pool,shard,stage,priority,mandatory,state)
            VALUES(:r,'argument:local',:shard,:phase,1,true,:state) RETURNING id""",
            r=task.id,
            shard=shard,
            phase=phase,
            state="QUEUED" if initial else "WAITING",
        ).scalar_one()
        units[phase] = unit
        for i, upstream in enumerate(pipeline.reads(phase, plan.mode) or [None]):
            op.query(
                """INSERT INTO work_input(unit_id,run_id,position,digest,upstream_id)
                VALUES(:u,:r,:i,:d,:up)""",
                u=unit,
                r=task.id,
                i=i,
                d=plan.fingerprint,
                up=units.get(upstream),
            )
        op.query(
            """INSERT INTO execution_binding(unit_id,component_id,policy,limits)
            VALUES(:u,:c,'argument-local',:limits)""",
            u=unit,
            c=component.id,
            limits=Jsonb(route),
        )
        step = op.insert(
            "argument_step",
            run_id=op.target,
            ai_run_id=task.id,
            work_unit_id=unit,
            skill=pipeline.SKILLS[phase],
            phase=phase,
            round=2
            if phase in ("followup", "rebuttal")
            else 1
            if phase in ("challenge", "response")
            else 0,
            context_digest=digest(scope.context(plan.scope)),
            prompt_version=argument_roles.version(phase, plan.mode),
        )
        if not ai_billing.reserve(op.db, task, 0, defaults=(0, 0, 0), key=step):
            raise Problem(409, "BUDGET_BLOCKED")
    ai.change(op.db, task.id, "QUEUED")
    ai.enqueue(op.db, task.id)


def argument_control(op, key, b):
    fields(b, ("action", "reason"))
    reason = string(b["reason"], 1000)
    row = run(op)
    op.match(row.revision)
    plan = scope.load_plan(op, row.plan_id)
    action = b["action"]
    if action not in actions(row, not scope.valid(op, plan)):
        conflict()
    if action == "resume" and (
        plan.payload["route"] != scope.local_route()
        or (len(plan.payload["phases"]) > 1 and not scope.standard())
    ):
        raise Problem(412)
    state = {"pause": "PAUSED", "resume": "QUEUED", "cancel": "CANCELLED"}[action]
    if (
        action == "resume"
        and op.query("""SELECT 1 FROM work_attempt a JOIN argument_step s
        ON a.unit_id=s.work_unit_id WHERE s.run_id=:target AND a.ended_at IS NULL""").first()
    ):
        conflict()
    if action == "cancel":
        op.query("""UPDATE ai_outbox SET state='cancelled' WHERE unit_id IN
            (SELECT work_unit_id FROM argument_step WHERE run_id=:target) AND state='ready'""")
        op.query(
            """UPDATE work_unit SET state='CANCELLED' WHERE run_id=:r
            AND state IN ('QUEUED','RUNNING','WAITING')""",
            r=row.ai_run_id,
        )
        ai_billing.adjust(op.db, ai.run_row(op.db, row.ai_run_id), "cancel", "release")
    op.query(
        """UPDATE argument_run SET revision=revision+1,state=:s,stop_reason=:reason
             WHERE id=:target""",
        s=state,
        reason=reason if action != "resume" else None,
    )
    ai.change(op.db, row.ai_run_id, state)
    return event(op, run(op), action, reason)
