"""主办按版处理论证。由 Workspace 负责任期、案件锁、幂等及拒绝审计。"""

from psycopg.types.json import Jsonb

from . import (
    ai,
    argument_pipeline,
    argument_roles,
    argument_scope,
    arguments,
    intake_tasks,
    reasoning,
)
from .access import as_id
from .operations import conflict, fields, invalid, string
from .organization import check
from .protocol import Problem


def _load(op):
    row = arguments.run(op)
    op.match(row.revision)
    plan = argument_scope.load_plan(op, row.plan_id)
    if not argument_scope.standard() or "review" not in plan.payload["phases"]:
        raise Problem(404)
    if not argument_scope.valid(op, plan):
        raise Problem(412)
    if row.mode not in ("standard", "limited") or row.state != "AWAITING_REVIEW":
        conflict()
    return row, plan, argument_pipeline.view(op, row)


def _finish(op, row, action, state=None, **receipt):
    op.query(
        """UPDATE argument_run SET revision=revision+1,state=:state,
                stop_reason=CASE WHEN state=:state THEN stop_reason ELSE NULL END
                WHERE id=:target AND revision=:revision""",
        state=state or row.state,
        revision=row.revision,
    )
    if state:
        ai.change(op.db, row.ai_run_id, state)
    return arguments.event(op, arguments.run(op), action) | receipt


def _major_conflicts(op, plan):
    props = {op.rows[s["id"]]["prop"] for s in plan.scope["sources"] if s["kind"] == "fact"}
    return [
        r["id"]
        for r in op.rows.values()
        if r["kind"] == "issue"
        and r["current"]
        and r["prop"] in props
        and r["risk"] == "重大"
        and r["state"] != "律师已处理"
    ]


def _gates(op, row, plan, report):
    blockers = list(plan.payload["blockers"])
    if not report["review_current"] or not report["review_set"]:
        blockers.append("未完成针对当前版本的独立审查")
    checks = report["checks"]
    if (
        len(checks) != 7
        or {r["dimension"] for r in checks} != set(argument_roles.DIMENSIONS)
        or any(r["status"] == "not_run" for r in checks)
    ):
        blockers.append("七项审查未全部执行")
    if any(r["status"] == "issue" for r in checks):
        blockers.append("仍有独审发现的问题，请修复并重新审查")
    if _major_conflicts(op, plan):
        blockers.append("关联事实存在重大冲突，须在事实账本由律师处理，仅有解释不足")
    # 只能读取运行中已采纳的执行结果。即使表面七项通过，也不放行未查的来源。
    required = {"draft", "preread", "challenge", "review"}
    challenged = {p["key"] for p in report["parts"] if p["kind"] == "challenge"}
    if challenged:
        required.add("response")
    if row.mode == "limited":
        if row.coverage.get("uncovered"):
            blockers.append("仍有未执行的交锋检查")
        areas = row.coverage.get("directions", {})
        if any(areas.get(a) not in ("已检查", "不适用") for a in argument_roles.AREAS):
            blockers.append("交锋方向尚未查全")
    if row.mode == "limited" and row.round == 2:
        required.update(("followup", "rebuttal"))
    completed = set()
    for step in op.query(
        """SELECT s.phase,s.skill,s.prompt_version,w.uncovered
            FROM argument_step s JOIN work_result w ON w.id=s.accepted_result_id
            AND w.unit_id=s.work_unit_id
            JOIN work_unit u ON u.id=w.unit_id AND u.accepted_result_id=w.id
            WHERE s.run_id=:run AND u.state='SUCCEEDED' AND w.execution_status='SUCCEEDED'
            AND w.quality_status='VALIDATED'""",
        run=row.id,
    ):
        if (
            not step.uncovered
            and argument_pipeline.SKILLS.get(step.phase) == step.skill
            and argument_roles.version(step.phase, row.mode) == step.prompt_version
        ):
            completed.add(step.phase)
    if (
        not required <= completed
        or not report["preread"]
        or {p["target"] for p in report["parts"] if p["kind"] == "response"} != challenged
    ):
        blockers.append("必查步骤未通过校验或仍有材料未覆盖")
    if any(i["state"] not in ("resolve", "reject", "reserve") for i in report["issues"]):
        blockers.append("请逐项核实并记录处理或保留争议决定")
    if any(
        i["severity"] == "major" and i["state"] not in ("resolve", "reserve")
        for i in report["issues"]
    ):
        blockers.append("存在未处理的重大问题")
    if any(r["status"] == "insufficient" for r in checks) and not report["issues"]:
        blockers.append("资料不足项缺少处理记录")
    residual = (
        any(c["status"] != "pass" for c in checks)
        or any(r["gap"] or not r["support"] or not r["facts"] for r in plan.scope["rows"])
        or bool(plan.payload["request"]["excluded"])
        or any(i["state"] == "reserve" for i in report["issues"])
    )
    can_decide = bool(
        argument_scope.standard()
        and row.mode in ("standard", "limited")
        and row.state == "AWAITING_REVIEW"
        and report["review_current"]
        and report["review_set"]
    )
    if residual and not blockers:
        blockers.append("有证据缺口或未决事项，只可批准保留争议的工作底稿")
        return {
            "can_approve": False,
            "can_reserve": can_decide,
            "blockers": blockers,
            "can_decide": can_decide,
        }
    return {
        "can_approve": can_decide and not blockers,
        "can_reserve": False,
        "blockers": blockers,
        "can_decide": can_decide,
    }


def _options(op, plan, report):
    board = reasoning.reasoning_view(op, None, {})
    targets = []

    def target(kind, item, label):
        targets.append(
            {
                "kind": kind,
                "target_id": item["id"],
                "target_revision": item["revision"],
                "label": label,
            }
        )

    for item in board["rows"]:
        if item["id"] in plan.scope["row_ids"] and item["state"] == "CONFIRMED":
            target("supplement", item, item["element"])
    for s in plan.scope["sources"]:
        if s["kind"] == "fact":
            target("verify_fact", op.rows[s["id"]], s["alias"] + " " + s["text"][:100])
        if s["kind"] == "law":
            target("verify_law", s["metadata"], s["alias"] + " " + s["metadata"]["title"])
    for p in report["parts"]:
        if p["kind"] in ("claim", "response"):
            target("revise", p, p["key"] + " " + p["text"][:100])
    # 新任务尚无编号，按旧任务或指定原件授予的权限不覆盖新任务。
    allowed = set(
        op.query("""SELECT grantee_id FROM case_grant
        WHERE firm_id=:firm AND case_id=:cid AND action='upload' AND scope_kind='case'
          AND state='active' AND valid_from<=:now AND valid_until>:now""").scalars()
    )
    people = [
        {
            "owner_id": str(p.owner_id),
            "display_name": p.display_name,
            "can_receive": p.owner_id == op.viewer or p.owner_id in allowed,
        }
        for p in intake_tasks.people(op)
    ]
    return {"matrix_version": board["version"], "people": people, "targets": targets}


def status(op, row, plan, report):
    """调用方已按当前授权重建同一范围，过期时禁止加载旧正文。"""
    transfers = []
    latest = {i["risk_key"]: i["id"] for i in report["issues"]}
    for r in op.query(
        """SELECT a.id,i.risk_key,a.kind,a.task_id,t.state,a.receipt
          FROM argument_action a JOIN argument_issue i ON i.run_id=a.run_id AND i.id=a.issue_id
          LEFT JOIN case_task t ON t.id=a.task_id WHERE a.run_id=:r ORDER BY a.created_at,a.id""",
        r=row.id,
    ):
        if r.risk_key in latest:
            transfers.append(
                {
                    "id": str(r.id),
                    "issue_id": latest[r.risk_key],
                    "kind": r.kind,
                    "task_id": str(r.task_id) if r.task_id else None,
                    "task_state": r.state,
                    "target_id": r.receipt["target_id"],
                }
            )
    decision = (
        op.query(
            """SELECT choice,scope,reason,residual_risks,strategy_effect FROM argument_decision
            WHERE run_id=:r ORDER BY created_at DESC LIMIT 1""",
            r=row.id,
        )
        .mappings()
        .first()
    )
    writable = (
        argument_scope.standard()
        and row.mode in ("standard", "limited")
        and row.state == "AWAITING_REVIEW"
    )
    options = (
        _options(op, plan, report)
        if writable
        else {"targets": [], "people": [], "matrix_version": None}
    )
    return (
        _gates(op, row, plan, report)
        | options
        | {
            "can_revise": writable,
            "transfers": transfers,
            "decision": dict(decision) if decision else None,
        }
    )


def _require_revision(requested, current):
    if type(requested) is not int or requested != current:
        raise Problem(412)


def _issue(op, report):
    if not report["review_current"]:
        raise Problem(409, "REVIEW_BLOCKED")
    key = str(as_id(op.ctx.request.path_params["issue_id"]))
    for issue in report["issues"]:
        if issue["id"] == key:
            return issue
    raise Problem(404)


def _references(op, row, aliases):
    check(
        isinstance(aliases, list)
        and len(aliases) <= 100
        and all(isinstance(a, str) for a in aliases)
    )
    check(len(set(aliases)) == len(aliases))
    sources = {
        s.alias: s
        for s in op.query(
            """SELECT id,alias,payload FROM argument_source
        WHERE snapshot_id=:snapshot AND firm_id=:firm AND case_id=:cid""",
            snapshot=row.snapshot_id,
        )
    }
    check(all(a in sources and not a.startswith("M") for a in aliases))
    return [sources[a] for a in aliases]


def argument_revision(op, key, b):
    fields(b, ("prior_revision", "text", "source_aliases", "reason"))
    row, _plan, report = _load(op)
    ident = as_id(op.ctx.request.path_params["part_id"])
    if not any(
        p["id"] == str(ident) and p["kind"] in ("claim", "response") for p in report["parts"]
    ):
        raise Problem(404)
    part = op.query(
        "SELECT * FROM argument_part WHERE run_id=:target AND id=:part", part=ident
    ).one()
    _require_revision(b["prior_revision"], part.revision)
    body = string(b["text"], 4000)
    refs = _references(op, row, b["source_aliases"])
    payload = dict(
        part.payload,
        text=body,
        reason=string(b["reason"], 1000),
        refs=[{"alias": s.alias, "version": s.payload["version"]} for s in refs],
    )
    new = op.insert(
        "argument_part",
        run_id=row.id,
        snapshot_id=row.snapshot_id,
        stable_key=part.stable_key,
        revision=part.revision + 1,
        previous_id=part.id,
        kind=part.kind,
        author="lawyer",
        target_part_id=part.target_part_id,
        body=body,
        payload=Jsonb(payload),
    )
    for src, ref in zip(refs, payload["refs"], strict=True):
        op.insert(
            "argument_ref",
            run_id=row.id,
            snapshot_id=row.snapshot_id,
            part_id=new,
            source_id=src.id,
            payload=Jsonb(ref),
        )
    return _finish(op, row, "revision", "STALE", part_id=str(new))


def argument_disposition(op, key, b):
    fields(b, ("choice", "reason", "scope", "prior_revision", "source_aliases"), ("action_id",))
    row, plan, report = _load(op)
    issue = _issue(op, report)
    _require_revision(b["prior_revision"], issue["revision"])
    choice = b["choice"]
    if choice not in ("accept", "reject", "defer", "return", "resolve", "reserve", "reopen"):
        invalid()
    if choice == "reopen" and issue["state"] == "open":
        conflict()
    refs = _references(op, row, b["source_aliases"])
    if choice == "resolve" and (not refs or _major_conflicts(op, plan)):
        raise Problem(409, "REVIEW_BLOCKED")
    if (
        "action_id" in b
        and not op.query(
            """SELECT a.id FROM argument_action a
        JOIN argument_issue i ON i.id=a.issue_id WHERE a.id=:id AND a.run_id=:target
        AND i.risk_key=:risk""",
            id=as_id(b["action_id"], 400),
            risk=issue["risk_key"],
        ).first()
    ):
        raise Problem(404)
    prev = op.query(
        "SELECT * FROM argument_issue WHERE run_id=:target AND id=:id", id=issue["id"]
    ).one()
    payload = dict(
        prev.payload,
        source_aliases=b["source_aliases"],
        action_id=b.get("action_id"),
        finding=prev.payload.get("finding", prev.reason),
    )
    new = op.insert(
        "argument_issue",
        run_id=row.id,
        check_id=prev.check_id,
        risk_key=prev.risk_key,
        severity=prev.severity,
        scope=string(b["scope"], 1000),
        state=choice,
        previous_id=prev.id,
        actor_id=op.viewer,
        reason=string(b["reason"], 1000),
        revision=prev.revision + 1,
        payload=Jsonb(payload),
    )
    return _finish(op, row, "disposition", issue_id=str(new))


def _supplement(op, b, options, target):
    if options["matrix_version"] != b["matrix_version"]:
        raise Problem(412)
    owner = as_id(b["owner_id"], 400)
    if not any(p["owner_id"] == str(owner) and p["can_receive"] for p in options["people"]):
        raise Problem(403, "DENIED")
    # 当前 If-Match 约束论证版本。要件另有 target_revision，仍复用矩阵的写入与依据校验。
    original = op.target, op.body
    try:
        op.target = as_id(target)
        op.body = {"version": b["matrix_version"]}
        prior = reasoning.versions(op, target).first()
        _require_revision(b["target_revision"], prior.revision)
        available = reasoning.references(reasoning.snapshot(op))
        if prior.state != "CONFIRMED" or reasoning.stale(prior.payload, available):
            raise Problem(412)
        task = op.insert(
            "case_task",
            owner_id=owner,
            title=string(b["title"], 300),
            kind="supplement",
            related_id=prior.element_id,
        )
        reasoning.persist(
            op, prior, prior.payload, available, prior.state, prior.decision_reason, task
        )
        return task
    finally:
        op.target, op.body = original


def argument_action(op, key, b):
    kind = b.get("kind")
    if kind not in ("supplement", "verify_fact", "verify_law", "revise"):
        invalid()
    extra = ("owner_id", "title", "matrix_version") if kind == "supplement" else ()
    fields(b, ("action_key", "kind", "target_id", "target_revision", "reason", *extra))
    row, plan, report = _load(op)
    issue = _issue(op, report)
    action_key = as_id(b["action_key"], 400)
    target = str(as_id(b["target_id"], 400))
    if op.query(
        """SELECT 1 FROM argument_action a JOIN argument_issue i ON i.id=a.issue_id
        WHERE a.run_id=:target AND i.risk_key=:risk AND a.action_key=:k""",
        risk=issue["risk_key"],
        k=action_key,
    ).first():
        conflict()
    options = _options(op, plan, report)
    valid = next(
        (r for r in options["targets"] if r["kind"] == kind and r["target_id"] == target), None
    )
    if not valid:
        raise Problem(404)
    _require_revision(b["target_revision"], valid["target_revision"])
    reason = string(b["reason"], 1000)
    task = _supplement(op, b, options, target) if kind == "supplement" else None
    column = {
        "supplement": "element_id",
        "verify_fact": "fact_id",
        "verify_law": "citation_id",
        "revise": "part_id",
    }[kind]
    receipt = {"target_id": target, "target_revision": b["target_revision"], "kind": kind}
    action = op.insert(
        "argument_action",
        run_id=row.id,
        issue_id=issue["id"],
        action_key=action_key,
        kind=kind,
        task_id=task,
        owner_id=b.get("owner_id"),
        reason=reason,
        receipt=Jsonb(receipt),
        **{column: target},
    )
    return _finish(
        op,
        row,
        "action",
        action_id=str(action),
        task_id=str(task) if task else None,
        target_id=target,
    )


def argument_decision(op, key, b):
    fields(
        b,
        (
            "review_set",
            "content_digest",
            "choice",
            "scope",
            "reason",
            "residual_risks",
            "strategy_effect",
        ),
    )
    row, plan, report = _load(op)
    choice = b["choice"]
    if choice not in ("approve", "reserve", "return"):
        invalid()
    if b["review_set"] != report["review_set"] or b["content_digest"] != report["content_digest"]:
        raise Problem(412)
    gates = _gates(op, row, plan, report)
    if not gates[
        {"approve": "can_approve", "reserve": "can_reserve", "return": "can_decide"}[choice]
    ]:
        raise Problem(409, "REVIEW_BLOCKED")
    risks = b["residual_risks"]
    check(
        isinstance(risks, list)
        and len(risks) <= 100
        and (choice == "return" or bool(risks) == (choice == "reserve"))
    )
    risks = [string(x, 1000) for x in risks]
    ident = op.insert(
        "argument_decision",
        run_id=row.id,
        review_set=report["review_set"],
        actor_id=op.viewer,
        choice=choice,
        content_digest=report["content_digest"],
        scope=string(b["scope"], 1000),
        reason=string(b["reason"], 1000),
        residual_risks=Jsonb(risks),
        strategy_effect=string(b["strategy_effect"], 1000),
    )
    state = {"approve": "APPROVED", "reserve": "RESERVED", "return": "STALE"}[choice]
    return _finish(op, row, "decision", state, decision_id=str(ident))
