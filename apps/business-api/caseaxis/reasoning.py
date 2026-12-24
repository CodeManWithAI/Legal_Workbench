"""主办逐要件核对当前可见依据。历史只追加，律师判断不改变事实。"""

from collections import defaultdict

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import evidence_graph, intake_tasks, legal_citations, retrieval
from .access import as_id, manage
from .operations import conflict, digest, fields, invalid, string
from .organization import check, ids
from .protocol import Problem
from .retrieval_scope import scope

TEXT = {
    "claim": 300,
    "issue": 300,
    "element": 300,
    "burden": 300,
    "gap": 1000,
    "advice": 1000,
    "reason": 1000,
}
LINKS = {
    "fact_ids": ("facts", "fact_id"),
    "citation_ids": ("citations", "citation_id"),
    "support_ids": ("sources", "unit_id"),
    "counter_ids": ("sources", "unit_id"),
}


def enabled(db):
    return bool(db.scalar(text("SELECT to_regclass('public.reasoning_version') IS NOT NULL")))


def authorize(op):
    if not enabled(op.db):
        raise Problem(404)
    manage(op.case)


def suggestions(case_type):
    """按案件类型提供核对方向，不引用未知条文，也不预判法院认定。"""
    if case_type == "民间借贷":
        prompts = [
            (
                "借款是否足额交付",
                "实际交付金额及收款人",
                "从主张交付的一方核对付款与到账依据。若收款人不同，另查代收指示，结合适用法源判断责任分配。",
                "逐笔对照借条、银行回单和收款确认。差额单独待核，查找现金、分笔付款及代收凭证。",
            ),
            (
                "双方是否形成借款合意",
                "主体身份与款项性质",
                "从主张借贷关系的一方核对合意依据。有其他交易解释时，另列提出方及其材料。",
                "对照借据、聊天上下文及交易背景，核查同名主体、签署人和账户归属。",
            ),
            (
                "是否已经清偿",
                "还款与本笔债务的对应关系",
                "从主张已还款的一方核对清偿凭证，另查收款方的异议和适用例外。",
                "核对还款日期、收款账户、附言及结清记录，分开标记不同债务。",
            ),
        ]
    else:
        prompts = [
            (
                "请求依据是否成立",
                "请求所依赖的关键事实",
                "先列出提出该事实的当事人和可提供的材料，结合适用条款核查例外或责任转移。",
                "对照诉求与法律依据，逐项补齐支持材料及可能的相反材料。",
            ),
            (
                "对方提出了哪些异议",
                "影响请求的相反事实",
                "核对哪个当事人提出异议、谁持有相关资料，并查明该争点适用的证明责任规则。",
                "调取异议原文及完整上下文，逐一核对争议事项。",
            ),
        ]
    return [{"issue": i, "element": e, "burden": b, "advice": a} for i, e, b, a in prompts]


def snapshot(op):
    case = op.query("SELECT goal,case_type FROM case_file WHERE firm_id=:firm AND id=:cid").one()
    from .case_profiles import for_matrix
    profile, prompts = for_matrix(op, case.case_type)
    selected = scope(op, False)
    sources = [retrieval.describe(op, selected[k]) for k in sorted(selected)]
    facts = [
        {
            "id": fact["id"],
            "text": fact["statement"],
            "source_ids": list(dict.fromkeys(k for k, _ in refs)),
        }
        for fact, refs in evidence_graph.confirmed(op.rows, selected)
    ]
    citations = [c for c in legal_citations.list_citations(op) if c["approved"]]
    version = digest(
        [
            str(op.cid),
            str(op.viewer),
            op.case.revision,
            sources,
            facts,
            citations,
        ]
    )
    return {
        "claim": case.goal or "",
        "version": version,
        "sources": sources,
        "facts": facts,
        "citations": citations,
        **({"rule_profile": profile} if profile else {}),
        "suggestions": prompts + suggestions(case.case_type),
        "people": [dict(p) for p in intake_tasks.people(op)],
    }


def references(data):
    return {"rule_profile": data.get("rule_profile")} | {
        name: {item["id"]: item for item in data[name]}
        for name in ("facts", "sources", "citations")
    }


def stale(row, available):
    return row.get("rule_profile") != available.get("rule_profile") or any(
        not set(row[k]) <= available[name].keys() for k, (name, _) in LINKS.items()
    )


def warnings(row):
    messages = []
    for field, message in (
        ("citation_ids", "缺少已核验的法律依据及适用版本"),
        ("burden", "举证责任待核对"),
        ("fact_ids", "尚未关联律师确认事实"),
        ("support_ids", "缺少支持证据"),
        ("counter_ids", "尚未关联反向材料，请核查有无异议"),
    ):
        if not row[field]:
            messages.append(message)
    if row["state"] == "STALE":
        messages.insert(0, "所引依据已失效或被替代，请重新选择并复核")
    return messages


def versions(op, key=None):
    """仅取本案本人数据，关联历史保留原判断与任务负责人。"""
    clause = " AND e.id=:target" if key else ""
    return op.query(
        """SELECT v.*,a.display_name,t.title,t.state AS task_state,t.owner_id AS assignee,
             ta.display_name AS assignee_name
        FROM reasoning_element e JOIN reasoning_version v ON v.element_id=e.id
        JOIN case_member m ON m.id=v.author_id
        JOIN firm_member f ON f.id=m.membership_id JOIN account a ON a.id=f.account_id
        LEFT JOIN case_task t ON t.id=v.task_id
        LEFT JOIN case_member tm ON tm.id=t.owner_id
        LEFT JOIN firm_member tf ON tf.id=tm.membership_id
        LEFT JOIN account ta ON ta.id=tf.account_id
        WHERE e.firm_id=:firm AND e.case_id=:cid AND e.owner_id=:viewer"""
        + clause
        + " ORDER BY e.created_at DESC,e.id,v.revision DESC"
    )


def project(history, available):
    current = history[0]
    saved = [v for v in history if not v.task_id]
    latest = saved[0]
    state = "STALE" if stale(current.payload, available) else current.state
    row = dict(
        current.payload,
        id=str(current.element_id),
        state=state,
        revision=current.revision,
        reviewer=latest.display_name if latest.decision_reason else "",
        reviewed_at=latest.created_at.isoformat() if latest.decision_reason else None,
        decision_reason=latest.decision_reason,
        history=[
            {
                "revision": v.revision,
                "state": v.state,
                "at": v.created_at.isoformat(),
                "reviewer": v.display_name,
                "decision_reason": v.decision_reason,
                "element": v.payload["element"],
            }
            for v in saved[1:]
        ],
        tasks=[
            {
                "id": str(v.task_id),
                "title": v.title,
                "state": v.task_state,
                "owner_id": str(v.assignee),
                "display_name": v.assignee_name,
            }
            for v in history
            if v.task_id
        ],
    )
    row["warnings"] = warnings(row)
    if current.payload.get("rule_profile") != available.get("rule_profile"):
        row["warnings"][0] = "案由或规则版本已变更，请按当前规则修订后重新核验"
    return row


def reasoning_view(op, key, body):
    data = snapshot(op)
    available = references(data)
    groups = defaultdict(list)
    for version in versions(op):
        groups[version.element_id].append(version)
    return data | {"rows": [project(group, available) for group in groups.values()]}


def current(op, key, body, *, edit=False):
    data = snapshot(op)
    if body["version"] != data["version"]:
        raise Problem(412)
    prior = None
    available = references(data)
    if key:
        prior = versions(op, key).first()
        if prior is None:
            raise Problem(404)
        op.match(prior.revision)
        if not edit and stale(prior.payload, available):
            raise Problem(412)
    return prior, available


def persist(op, prior, payload, available, state="DRAFT", reason="", task_id=None):
    # 所选事实的全部正反依据也要经过本次核权，即使律师未将它们列作直接支持。
    source_ids = set(payload["support_ids"] + payload["counter_ids"])
    for fact in payload["fact_ids"]:
        source_ids.update(available["facts"][fact]["source_ids"])
    if source_ids:
        op.allowed({available["sources"][uid]["item_id"] for uid in source_ids})
    element_id = prior.element_id if prior else op.insert("reasoning_element", owner_id=op.viewer)
    revision = prior.revision + 1 if prior else 1
    version_id = op.insert(
        "reasoning_version",
        element_id=element_id,
        author_id=op.viewer,
        revision=revision,
        state=state,
        payload=Jsonb(payload),
        snapshot=op.body["version"],
        decision_reason=reason,
        task_id=task_id,
    )
    for field, (_, column) in LINKS.items():
        if payload[field]:
            op.query(
                f"""INSERT INTO reasoning_basis(firm_id,case_id,version_id,{column},side)
                    SELECT :firm,:cid,:version_id,unnest(CAST(:refs AS uuid[])),:side""",
                refs=payload[field],
                version_id=version_id,
                side=field.removesuffix("_ids") if column == "unit_id" else None,
            )
    op.target = element_id
    op.meta.update(state=state, snapshot=op.body["version"])
    if task_id:
        op.meta["task_id"] = str(task_id)
    return {"id": str(element_id), "revision": revision}


def reasoning_edit(op, key, body):
    fields(body, ("version", *TEXT, *LINKS))
    prior, available = current(op, key, body, edit=True)
    payload = {}
    for name, limit in TEXT.items():
        value = body[name]
        optional = name not in ("claim", "issue", "element")
        payload[name] = "" if optional and value == "" else string(value, limit)
    for field in LINKS:
        payload[field] = ids(body[field]) if body[field] != [] else []
    check(set(payload["support_ids"]).isdisjoint(payload["counter_ids"]))
    if available.get("rule_profile"):
        payload["rule_profile"] = available["rule_profile"]
    if stale(payload, available):
        raise Problem(404)
    return persist(op, prior, payload, available)


def reasoning_create(op, key, body):
    return reasoning_edit(op, key, body)


def reasoning_decision(op, key, body):
    fields(body, ("version", "decision", "reason"))
    prior, available = current(op, key, body)
    if prior.state != "DRAFT":
        conflict()
    p = prior.payload
    if body["decision"] == "confirm":
        check(p["citation_ids"] and p["burden"])
        check((p["support_ids"] and p["fact_ids"]) or p["gap"])
        state = "CONFIRMED"
    elif body["decision"] == "reject":
        state = "REJECTED"
    else:
        invalid()
    return persist(op, prior, p, available, state, string(body["reason"], 1000))


def reasoning_task(op, key, body):
    fields(body, ("version", "owner_id", "title"))
    prior, available = current(op, key, body)
    if prior.state == "REJECTED":
        conflict()
    owner = as_id(body["owner_id"], 400)
    if owner not in {p.owner_id for p in intake_tasks.people(op)}:
        invalid()
    task_id = op.insert(
        "case_task",
        owner_id=owner,
        title=string(body["title"], 300),
        kind="supplement",
        related_id=prior.element_id,
    )
    return persist(op, prior, prior.payload, available, prior.state, prior.decision_reason, task_id)
