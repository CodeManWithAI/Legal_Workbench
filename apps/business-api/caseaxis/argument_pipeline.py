"""同一运行内的独立输入、逐条意见和按版审查。执行与阅读入口须先重验任期及范围。"""

import re
import unicodedata

from psycopg.types.json import Jsonb

from . import argument_roles as roles
from . import argument_scope
from .operations import digest

READS = roles.READS
SKILLS = {"draft": "C18", "response": "C18", "challenge": "C19", "preread": "C20", "review": "C20"}
SKILLS.update(followup="C19", rebuttal="C18")


def reads(phase, mode):
    if phase == "review" and mode == "limited":
        return (*READS[phase], "followup", "rebuttal")
    return READS[phase]


RANK = {"major": 0, "normal": 1, "minor": 2}
ORDER = {"precheck": 0, "claim": 1, "challenge": 2, "response": 3}
TRANSACTION = re.compile(
    r"第[一二三四五六七八九十百零\d]+笔|[\d]{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?"
    r"|(?:流水号|交易号|凭证号)[：:\s]*[\w-]+"
)
GROUNDS = {
    "amount": re.compile(r"差额|相差|金额差异|金额不符|数额不一致"),
    "nature": re.compile(r"(?:款项|资金|转账|交易)性质|投资款|货款还是借款"),
    "identity": re.compile(r"同一笔|交易对应|交易对象|款项对应"),
}


def _order(p):
    return ORDER[p.kind], RANK.get(p.payload.get("risk"), 3), p.stable_key


def _parts(op, row, phases=None):
    """预读和起稿完全不查前序。生成时只传已采纳步骤的结构化业务记录。"""
    if phases == ():
        return [], []
    clause = (
        "" if phases is None else "AND s.phase=ANY(:phases) AND s.accepted_result_id IS NOT NULL"
    )
    entries = op.query(
        f"""SELECT p.*,s.phase FROM argument_part p JOIN argument_run r ON r.id=p.run_id
        LEFT JOIN argument_step s ON s.run_id=p.run_id AND s.id=p.step_id
        WHERE r.firm_id=:firm AND r.case_id=:cid AND r.owner_id=:viewer
          AND r.id=:run AND r.snapshot_id=:snapshot AND p.kind<>'check' {clause}
        ORDER BY p.stable_key,p.revision DESC""",
        run=row.id,
        snapshot=row.snapshot_id,
        phases=list(phases or ()),
    )
    current, history = {}, []
    for p in entries:
        if p.stable_key in current:
            history.append(p)
        else:
            current[p.stable_key] = p
    return sorted(current.values(), key=_order), history


def _adverse_order(ctx):
    """只在授权 E 编号内查找不利原文。优先展示明确反证、已核原话和矛盾线索，不截断其他材料。"""
    counter = {key for row in ctx["rows"] for key in row["counter"]}
    actual = {s["alias"] for s in ctx["actual_statements"]}
    pattern = re.compile(r"否认|未(?:付|收|交付)|并非|撤回|更正|不一致|异议|差额|另案|已经?清偿")

    def priority(src):
        if src["alias"] in counter:
            return 0
        if src["alias"] in actual:
            return 1
        return 2 if pattern.search(src["text"]) else 3

    evidence = [s for s in ctx["sources"] if s["kind"] == "evidence"]
    return sorted(evidence, key=priority) + [s for s in ctx["sources"] if s["kind"] != "evidence"]


def packet(op, row, plan):
    """从冻结的材料和本步骤的前序白名单重建上下文，不使用前一次模型会话。"""
    if row.snapshot_id != plan.snapshot_id or row.phase not in READS:
        raise ValueError("INVALID_ROLE_INPUT")
    ctx = argument_scope.context(plan.scope)
    if row.phase == "challenge" and getattr(row, "mode", "standard") == "limited":
        ctx["survey"] = True
    if row.phase in ("challenge", "followup"):
        ctx["sources"] = _adverse_order(ctx)
    parts, _ = _parts(op, row, reads(row.phase, getattr(row, "mode", "standard")))
    ctx["parts"] = [p.payload for p in parts]
    return roles.prepare(row.step, plan.fingerprint, row.phase, ctx)


def _normal(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def _risk(challenge):
    """目标在同一争点内唯一对应一行要件。新增引文与措辞变化不增加风险。"""
    text = challenge["gap"] + " " + challenge["text"]
    matches = [key for key, pattern in GROUNDS.items() if pattern.search(text)]
    # 复合质疑和未知问题保留原缺口，避免用一个高频词把不同风险强行合并。
    reason = matches[0] if len(matches) == 1 else _normal(challenge["gap"] or challenge["text"])
    objects = sorted(set(TRANSACTION.findall(text)))
    amounts = sorted(str(n.normalize()) for n in roles._money(text))
    reason = challenge.get("ground") or reason
    transaction = digest([challenge.get("transaction"), objects, amounts])
    return challenge["target"], reason, transaction


def deduplicate(records):
    """保留首个编号，以较高严重性为主，保留其余同一问题的不同来源。"""
    risks = {}
    for current in records:
        index = _risk(current)
        prior = risks.get(index)
        if not prior:
            risks[index] = current
            continue
        main, other = sorted((prior, current), key=lambda r: RANK[r["risk"]])
        merged = {r["alias"]: r for r in main["refs"]}
        for ref in other["refs"]:
            merged.setdefault(ref["alias"], ref)
        risks[index] = main | {"key": prior["key"], "refs": list(merged.values())}
    return sorted(risks.values(), key=lambda r: (RANK[r["risk"]], r["key"]))


DIRECTIONS = {
    "事实": r"事实|时间|主体|代收|交易对应|同一笔|交易对象|款项对应",
    "证据": r"证据|凭证|原件|真实性|回单|指示|流水",
    "法律关系": r"法律关系|款项性质|借贷关系|委托关系|投资款",
    "举证责任": r"举证责任|证明责任",
    "法律适用": r"法律适用|适用法|法条|法源|适用条件",
    "程序": r"管辖|时效|程序|仲裁",
    "请求与计算": r"差额|相差|计算|金额|数额|利息|请求范围",
}
_GROUNDS = dict(
    GROUNDS,
    identity=re.compile(r"同一笔|交易对应|交易对象|款项对应|代收|收款人|账户不符"),
    source=re.compile(r"原件|签章|真伪|来源|真实性|流水号"),
    law=re.compile(DIRECTIONS["法律适用"]),
    burden=re.compile(DIRECTIONS["举证责任"]),
    procedure=re.compile(DIRECTIONS["程序"]),
)
_GROUND_LABEL = dict(
    zip(
        ("identity", "source", "nature", "burden", "law", "procedure", "amount"),
        DIRECTIONS,
        strict=True,
    )
)


def grounds(p):
    text = p["text"] + " " + p.get("gap", "")
    return {k for k, pattern in _GROUNDS.items() if pattern.search(text)} | (
        {p["ground"]} if p.get("ground") else set()
    )


def directions(parts, coverage):
    answers = {p["target"]: p for p in parts if p["kind"] == "response"}
    result = []
    for label, pattern in DIRECTIONS.items():
        keys = [
            p["key"]
            for p in parts
            if p["kind"] == "challenge"
            and (
                re.search(pattern, p["text"] + " " + p["gap"])
                or _GROUND_LABEL.get(p.get("ground")) == label
            )
        ]
        result.append(
            {
                "name": label,
                "status": coverage.get(label, "尚未检查"),
                "questions": keys,
                "remaining": [
                    key
                    for key in keys
                    if key not in answers or answers[key]["choice"] in ("gap", "unable")
                ],
            }
        )
    return result


def candidates(parts):
    """只有首轮重大质疑的回应引出可定位的新问题时才允许再问。"""
    prior = {p["key"]: p for p in parts if p["kind"] == "challenge"}
    result = {}
    for reply in parts:
        if reply["kind"] != "response":
            continue
        question = prior[reply["target"]]
        if question["risk"] != "major":
            continue
        target = question["target"]
        known = set().union(*(grounds(p) for p in prior.values() if p["target"] == target))
        fresh = grounds(reply) - known
        if not fresh or not re.search(
            r"疑|待核|核实|需查|不符|矛盾|不同|不明|缺少|未核|冲突|无法确认|需调取", reply["text"]
        ):
            continue
        if not reply["refs"] and not re.search(r"核实|核对|调取|查明", reply["text"]):
            continue
        result.setdefault(target, set()).update(fresh)
    return result


def filter_questions(parts, records):
    eligible = candidates(parts)
    seen = set()
    kept = []
    for question in deduplicate(records):
        target = question["target"]
        ground = question.get("ground")
        if (
            ground not in eligible.get(target, set())
            or (target, ground) in seen
            or question["risk"] != "major"
            or not _GROUNDS[ground].search(question["text"] + " " + question["gap"])
        ):
            continue
        seen.add((target, ground))
        kept.append(question)
    return kept


def changes(before, after):
    """只公开快照内的定位号。不同运行别名可能重排，按真实来源键比对。"""

    def index(scope):
        return {(s["kind"], s["id"]): s for s in scope["sources"]}

    old, new = index(before), index(after)
    changes = []
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        if a and b and (a | {"alias": b["alias"]}) == b:
            continue
        changes.append(
            {
                "before": a["alias"] if a else None,
                "after": b["alias"] if b else None,
                "change": "修订" if a and b else "新增" if b else "移出",
            }
        )
    return changes


def comparable(before, after):
    return all(
        not d["before"] or d["before"].startswith("M") for d in changes(before, after)
    ) and all(
        before[k] == after[k] for k in ("side", "opponent", "issue", "claim", "actual_statements")
    )


def compare(op, row, plan, report):
    if not row.parent_run_id:
        return None
    parent = op.query(
        """SELECT * FROM argument_run WHERE id=:parent AND case_id=:cid AND
        firm_id=:firm AND owner_id=:viewer AND issue_key=:issue AND purpose='ARGUMENT'""",
        parent=row.parent_run_id,
        issue=row.issue_key,
    ).first()
    if not parent:
        return None
    prior = argument_scope.load_plan(op, parent.plan_id)
    diff = changes(prior.scope, plan.scope)
    # 旧稿可能夹有已移出或撤权的原文。只有全部旧材料仍在本次授权内才显示旧意见。
    safe = comparable(prior.scope, plan.scope)
    old = view(op, parent)["parts"] if safe else []

    def by_element(parts):
        return {p["element"]: p for p in parts if p["kind"] == "claim"}

    def risks(parts, claim):
        return [
            {"key": p["key"], "risk": p["risk"], "gap": p["gap"], "impact": p["impact"]}
            for p in parts
            if p["kind"] == "challenge" and p["target"] == claim.get("key")
        ]

    previous = by_element(old)
    current = by_element(report["parts"])
    result = []
    for r in plan.scope["rows"]:
        key = r["alias"]
        a, b = previous.get(key, {}), current.get(key, {})
        result.append(
            {
                "element": key,
                "before": a.get("text"),
                "after": b.get("text"),
                "prior_risks": risks(old, a),
                "risks": risks(report["parts"], b),
                "remaining": b.get("gap") or r["gap"],
            }
        )
    return {"sources": diff, "hidden": not safe, "rows": result}


def _fingerprint(row, entries):
    # 审查锁定每一个被对照的原始段落版本。包括预读，排除决定与派单。
    return digest(
        [
            str(row.snapshot_id),
            [[p.stable_key, p.revision, str(p.id), p.body, p.payload] for p in entries],
        ]
    )


def _save_review(op, row, out, entries):
    parts = {p.stable_key: p for p in entries}
    preread = next((p for p in entries if p.kind == "precheck"), None)
    if not preread:
        raise ValueError("INVALID_ROLE_INPUT")
    review = op.insert(
        "argument_review_set",
        run_id=row.id,
        preread_step_id=preread.step_id,
        content_digest=_fingerprint(row, entries),
        payload=Jsonb({"step_id": str(row.step), "uncovered": out["uncovered"]}),
    )
    findings = {}
    for check in out["records"]:
        status, keys = check["status"], check["parts"]
        cid = op.insert(
            "argument_check",
            run_id=row.id,
            review_set=review,
            dimension=check["dimension"],
            status=status,
            reason=check["reason"],
            impact=check["impact"],
            repair=check["repair"],
            payload=Jsonb(check),
        )
        for key in keys:
            op.insert("argument_check_part", run_id=row.id, check_id=cid, part_id=parts[key].id)
        if status == "pass":
            continue
        # 多个审查维度可以指向同一缺陷。保留各自的检查记录和处理方向。
        challenges = [parts[k].payload for k in keys if parts[k].kind == "challenge"]
        targets = sorted({_risk(r) for r in challenges}) or sorted(keys)
        risk_key = digest([targets, _normal(check["reason"])])
        severe = status == "issue" or any(r["risk"] == "major" for r in challenges)
        if risk_key not in findings:
            findings[risk_key] = {
                "check_id": cid,
                "scope": check["impact"],
                "reason": check["reason"],
                "severity": "normal",
                "payload": {
                    "parts": [],
                    "refs": [],
                    "check_ids": [],
                    "routes": [],
                    "route": check["route"],
                    "repair": check["repair"],
                },
            }
        item = findings[risk_key]
        if severe:
            item["severity"] = "major"
        payload = item["payload"]
        payload["check_ids"].append(str(cid))
        for field, values in [
            ("parts", keys),
            ("refs", [r["alias"] for r in check["refs"]]),
            ("routes", [check["route"]]),
        ]:
            payload[field] = list(dict.fromkeys(payload[field] + values))
    for risk_key, item in findings.items():
        op.insert(
            "argument_issue",
            run_id=row.id,
            risk_key=risk_key,
            state="open",
            **(item | {"payload": Jsonb(item["payload"])}),
        )


def persist(op, row, out):
    """仅接收当次 roles.validate 成功的回执。由调用者在同一事务写入工作结果。"""
    if str(row.step) != out["step_id"] or out["skill_version"] != roles.version(
        row.phase, getattr(row, "mode", "standard")
    ):
        raise ValueError("INVALID_ROLE_RESULT")
    records = deduplicate(out["records"]) if row.phase == "challenge" else out["records"]
    prior, _ = _parts(op, row, reads(row.phase, getattr(row, "mode", "standard")))
    ids = {p.stable_key: p.id for p in prior}
    sources = {
        s.alias: s.id
        for s in op.query(
            "SELECT id,alias FROM argument_source WHERE snapshot_id=:snapshot AND firm_id=:firm AND case_id=:cid",
            snapshot=row.snapshot_id,
        )
    }
    for record in records:
        target = ids[record["target"]] if "target" in record else None
        part = op.insert(
            "argument_part",
            run_id=row.id,
            snapshot_id=row.snapshot_id,
            step_id=row.step,
            stable_key=record["key"],
            kind=record["kind"],
            body=record["text"],
            author=SKILLS[row.phase],
            payload=Jsonb(record),
            target_part_id=target,
        )
        for ref in record["refs"]:
            op.insert(
                "argument_ref",
                run_id=row.id,
                snapshot_id=row.snapshot_id,
                part_id=part,
                source_id=sources[ref["alias"]],
                payload=Jsonb(ref),
            )
    if row.phase == "review":
        _save_review(op, row, out, prior)


def _summary(payload):
    return payload | {"refs": [r["alias"] for r in payload["refs"]]}


def _display(p):
    return _summary(p.payload) | {
        "id": str(p.id),
        "revision": p.revision,
        "author": p.author,
        "key": p.stable_key,
        "text": p.body,
        "kind": p.kind,
        "round": 2
        if p.phase in ("followup", "rebuttal")
        else 1
        if p.kind in ("challenge", "response")
        else 0,
        "target_part_id": str(p.target_part_id) if p.target_part_id else None,
    }


def _missing(dimension):
    return {
        "id": None,
        "dimension": dimension,
        "status": "not_run",
        "reason": "尚无通过校验的独立审查结果",
        "text": "",
        "impact": "",
        "repair": "",
        "parts": [],
        "refs": [],
        "route": "none",
    }


def view(op, row):
    """按本运行展示，不将历史审核附到修订后的段落。过期材料由调用方屏蔽。"""
    entries, history = _parts(op, row)
    fingerprint = _fingerprint(row, entries)
    review = op.query(
        """SELECT s.* FROM argument_review_set s JOIN argument_run r ON s.run_id=r.id
        WHERE s.run_id=:run AND r.firm_id=:firm AND r.case_id=:cid AND r.owner_id=:viewer
        ORDER BY s.created_at DESC,s.id DESC LIMIT 1""",
        run=row.id,
    ).first()
    checks, issues = {}, []
    if review:
        for r in op.query(
            "SELECT * FROM argument_check WHERE run_id=:run AND review_set=:review",
            run=row.id,
            review=review.id,
        ):
            checks[r.dimension] = _summary(r.payload) | {
                "id": str(r.id),
                "dimension": r.dimension,
                "status": r.status,
                "reason": r.reason,
                "impact": r.impact,
                "repair": r.repair,
            }
        for r in op.query(
            """SELECT DISTINCT ON(i.risk_key) i.* FROM argument_issue i
             JOIN argument_check c ON i.check_id=c.id AND i.run_id=c.run_id
             WHERE i.run_id=:run AND c.review_set=:review
             ORDER BY i.risk_key,i.revision DESC""",
            run=row.id,
            review=review.id,
        ):
            issues.append(
                r.payload
                | {
                    "id": str(r.id),
                    "revision": r.revision,
                    "check_id": str(r.check_id),
                    "risk_key": r.risk_key,
                    "severity": r.severity,
                    "scope": r.scope,
                    "state": r.state,
                    "reason": r.reason,
                }
            )
        issues.sort(key=lambda i: RANK.get(i["severity"], 3))
    return {
        "parts": [_display(p) for p in entries if p.kind != "precheck"],
        "preread": [_display(p) for p in entries if p.kind == "precheck"],
        "history": [_display(p) for p in history],
        "review_set": str(review.id) if review else None,
        "review_current": bool(review and review.content_digest == fingerprint),
        "content_digest": fingerprint,
        "checks": [checks.get(d, _missing(d)) for d in roles.DIMENSIONS],
        "issues": issues,
    }
