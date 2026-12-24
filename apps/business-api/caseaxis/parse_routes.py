"""办公端按当前成员、收件和核对版本查询。仅提交引用，日志只保存回执。"""

import asyncio
import json
import re
from collections import Counter

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse

from . import ai, ai_dispatch, auth, parse_cloud, parse_formats, parse_jobs
from .access import as_id, manage
from .intake_access import Transfer, denied
from .operations import conflict, fields, string
from .organization import WORK, Workspace, check, impact
from .parse_quality import restrict_attachments
from .protocol import PREFIX, Problem
from .vault import Vault, digest

RUNS = """SELECT r.*,p.batch_id,p.item_id,p.file_version_id,p.previous_id,p.source_revision,p.profile,
  EXISTS(SELECT 1 FROM parse_input newer WHERE newer.previous_id=r.id) AS superseded,
  (r.active AND r.expires_at>clock_timestamp()) AS unexpired
  FROM parse_input p JOIN ai_run r ON r.id=p.run_id
  WHERE r.firm_id=:firm AND r.case_id=:cid AND r.purpose='PARSING'"""
BASE = PREFIX + "/cases/{case_id}/parsing/"


def visible(op, key):
    return key in op.docs and bool(set(op.rights[key]).intersection(WORK))


def require(op, key, act=None):
    if not visible(op, key):
        raise Problem(404)
    op.allowed([key], act, ready=False)


def can_control(op, r):
    return (
        op.manager
        and op.case.status == "办理中"
        and not r.superseded
        and (r.member_id == op.viewer or r.state in ai.FINAL | {"BLOCKED"})
        and op.docs[str(r.item_id)]["source_check"] == "CHECKED"
        and op.sources.get(str(r.item_id)) == r.source_revision
    )


def summary(op, r):
    control = can_control(op, r)
    owner = control and r.member_id == op.viewer
    paused = r.state == "BLOCKED" and r.reason == "TOOL_UNAVAILABLE"
    return jsonable_encoder(
        {
            "id": r.id,
            "item_id": r.item_id,
            "file_version_id": r.file_version_id,
            "batch_id": r.batch_id,
            "previous_id": r.previous_id,
            "status": r.state,
            "done": r.completed,
            "total": r.total,
            "failed": r.failed,
            "revision": r.revision,
            "created_at": r.created_at,
            "can_control": control,
            "can_cancel": owner and (r.state not in ai.FINAL | {"BLOCKED"} or paused),
            "can_retry": owner and r.profile == parse_jobs.PROFILE and r.unexpired and r.state in ("FAILED", "PARTIAL_SUCCESS"),
            "can_resume": owner and r.unexpired and paused,
            "can_reparse": control and r.state in ai.FINAL | {"BLOCKED"},
            "reprocess_scope": "full" if r.previous_id else None,
            "reason": r.reason,
            "profile": r.profile,
        }
    )


def usage(op):
    if not op.manager:
        raise Problem(403)
    dispatches = {}
    if parse_cloud.installed(op):
        dispatches = dict(op.query("""
            SELECT p.run_id, count(*) FROM parse_input p JOIN work_unit w ON w.run_id=p.run_id
            JOIN parse_dispatch d ON d.unit_id=w.id
            WHERE p.firm_id=:firm AND p.case_id=:cid GROUP BY p.run_id
        """).all())
    rows = op.query("""SELECT r.id, p.item_id, r.created_at, r.state, p.profile,
        count(l.run_id) AS calls, coalesce(sum(l.elapsed_ms), 0) AS elapsed_ms
        FROM parse_input p JOIN ai_run r ON r.id=p.run_id
        LEFT JOIN invocation_log l ON l.run_id=r.id
        WHERE r.firm_id=:firm AND r.case_id=:cid AND r.purpose='PARSING'
        GROUP BY r.id,p.item_id,p.profile ORDER BY r.created_at DESC,r.id""")
    items = []
    for row in rows.mappings():
        key = str(row.item_id)
        if visible(op, key):
            require(op, key)
            record = dict(row, name=op.docs[key]["original_name"])
            if row.profile != parse_jobs.PROFILE:
                record["dispatches"] = dispatches.get(row.id, 0)
            items.append(record)
    local = not any(i.get("dispatches") for i in items)
    return jsonable_encoder({"items": items, "local_only": local, "actual_cost": "0" if local else None})


def options(op):
    active = parse_formats.ready(op)
    available = active and op.manager and parse_cloud.installed(op)
    items = {}
    for key, doc in op.docs.items():
        if not visible(op, key):
            continue
        start = (
            active
            and op.manager
            and op.case.status == "办理中"
            and doc["source_check"] == "CHECKED"
            and key in op.sources
        )
        items[key] = {
            "item_id": key,
            "file_version_id": doc["file_version_id"],
            "name": doc["original_name"],
            "ext": doc["detected_type"],
            **parse_cloud.option(op, key, available),
            "revision": doc["revision"],
            "source_revision": op.sources.get(key, 0),
            "can_start": start,
            "can_review": "edit_split" in op.rights[key],
            "can_decide": "verify_material" in op.rights[key],
            "runs": [],
        }
    for run in op.query(RUNS + " ORDER BY r.created_at DESC,r.id"):
        key = str(run.item_id)
        if key in items:
            items[key]["runs"].append(summary(op, run))
            if run.source_revision == op.sources.get(key):
                items[key]["can_start"] = False
    return {
        "enabled": active,
        "items": list(items.values()),
        "can_start": active and op.manager and op.case.status == "办理中",
        "local_only": not any(i.get("provider") for i in items.values()),
        "estimated_cost": "0" if op.manager else None,
    }


def current(op, rid, lock=False):
    run = op.query(
        RUNS + " AND r.id=:r" + (" FOR UPDATE OF r" if lock else ""), r=as_id(rid)
    ).first()
    if not run:
        raise Problem(404)
    require(op, str(run.item_id))
    return run


def submit(op, previous=None):
    body = op.body
    manage(op.case)
    if not parse_formats.ready(op):
        raise Problem(503)
    if previous:
        fields(body, [], ["local_only", "parts", "routes", "mode", "confirmed"])
        check(not body.get("parts"))
        entries = [str(previous.item_id)]
    else:
        fields(body, ["items", "local_only"], ["routes", "mode", "confirmed"])
        check(
            isinstance(body["items"], list)
            and 0 < len(body["items"]) <= 100
        )
        entries = []
        for pick in body["items"]:
            check(isinstance(pick, dict))
            fields(pick, ["item_id", "file_version_id", "revision", "source_revision"])
            key = str(as_id(pick["item_id"]))
            require(op, key)
            op.allowed([key])
            d = op.docs[key]
            check(key not in entries)
            if (
                pick["file_version_id"] != d["file_version_id"]
                or type(pick["revision"]) != int
                or d["revision"] != pick["revision"]
                or type(pick["source_revision"]) != int
                or op.sources.get(key) != pick["source_revision"]
            ):
                raise Problem(412)
            entries.append(key)
    profiles = parse_cloud.profiles(op, entries)
    for key in entries:
        latest = op.query(
            RUNS + " AND p.item_id=:i AND p.source_revision=:s ORDER BY r.created_at DESC LIMIT 1",
            i=key,
            s=op.sources[key],
        ).first()
        if latest and (
            not previous or previous.id != latest.id or latest.state not in ai.FINAL | {"BLOCKED"}
        ):
            conflict()
    batch = op.insert("parse_batch", member_id=op.viewer, local_only=not profiles)
    runs = []
    for key in entries:
        run = parse_jobs.create(op, batch, key, previous, profiles.get(key, parse_jobs.PROFILE))
        runs.append({"item_id": key, "id": str(run.id), "revision": run.revision})
    op.meta.update(batch=str(batch), count=len(runs))
    return (
        {"id": str(batch), "runs": runs} if not previous else dict(**runs[0], batch_id=str(batch))
    )


def control(op, action):
    manage(op.case)
    run = current(op, op.target, True)
    if not can_control(op, run) or (run.member_id != op.viewer and action != "reparse"):
        raise Problem(412)
    op.match(run.revision)
    if action == "reparse":
        return submit(op, run)
    fields(op.body, [], ["parts"])
    parts = op.body.get("parts", [])
    check(isinstance(parts, list) and all(isinstance(x, str) for x in parts))
    if action == "cancel":
        if run.state in ai.FINAL or parts:
            conflict()
        row = ai.stop(op.db, run, "CANCELLED", "CANCELLED")
    else:
        if not parse_formats.ready(op) or ai_dispatch.eligible(op.db, run):
            conflict()
        if action == "resume":
            if run.state != "BLOCKED" or run.reason != "TOOL_UNAVAILABLE" or parts:
                conflict()
            ext = op.raw[str(run.item_id)].detected_type
            if not all(path.is_file() for path in parse_formats.executor(ext)):
                raise Problem(503)
        if action == "retry" and (run.profile != parse_jobs.PROFILE or run.state not in ("FAILED", "PARTIAL_SUCCESS")):
            conflict()
        affected = (
            op.query(
                """UPDATE work_unit SET state='QUEUED',retry_base=active_attempt_no,
             ready_at=clock_timestamp(),finished_at=NULL,accepted_result_id=NULL WHERE run_id=:r
             AND state=:prior AND (:all OR part=ANY(CAST(:parts AS text[])))
             RETURNING part""",
                r=run.id,
                all=not parts,
                prior="BLOCKED" if action == "resume" else "FAILED",
                parts=parts,
            )
            .scalars()
            .all()
        )
        if not affected or parts and sorted(affected) != sorted(parts):
            conflict()
        # 暂停前尚未领取的代次已有待发记录，恢复时只重新开放该代次。
        if action == "resume":
            op.query(
                """UPDATE ai_outbox o SET state='ready',due_at=clock_timestamp()
                FROM work_unit w WHERE w.id=o.unit_id AND w.run_id=:r AND w.state='QUEUED'
                AND o.state='closed' AND o.generation=w.active_attempt_no+1""",
                r=run.id,
            )
        ai.enqueue(op.db, run.id)
        row = ai.change(op.db, run.id, "QUEUED")
    return {"id": str(row.id), "revision": row.revision}


def runs(op):
    batch = op.ctx.request.query_params.get("batch_id")
    if op.action == "parse_batch":
        batch = op.target
    source = op.query(
        RUNS + (" AND p.batch_id=:b" if batch else "") + " ORDER BY r.created_at DESC",
        b=as_id(batch) if batch else None,
    ).all()
    rows = [r for r in source if visible(op, str(r.item_id))]
    if batch and not rows:
        raise Problem(404)
    if op.action == "parse_batch":
        if len(rows) != len(source):
            raise Problem(404)
        receipt = {"id": str(batch), "runs": [summary(op, r) for r in rows]}
        if op.manager:
            receipt.update(estimated_cost="0", actual_cost="0" if all(r.profile == parse_jobs.PROFILE for r in rows) else None)
        return receipt
    latest = {}
    for r in rows:
        latest.setdefault(r.item_id, r)
    statuses = Counter(r.state for r in latest.values())
    problems = Counter()
    pending = 0
    for rev in op.query(
        """SELECT q.* FROM parse_review q JOIN work_unit w ON q.work_id=w.id
         WHERE q.case_id=:cid AND q.firm_id=:firm AND q.run_id=ANY(CAST(:ids AS uuid[]))
         AND q.result_id=w.accepted_result_id""",
        ids=[r.id for r in latest.values()],
    ):
        if rev.issue:
            problems[rev.issue["code"]] += 1
        if rev.state not in ("ACCEPT", "REJECT"):
            pending += 1
    for r in latest.values():
        if r.failed:
            problems["UNCOVERED"] += r.failed
    duplicates = Counter(op.raw[str(i)].sha256 for i in latest)
    if any(n > 1 for n in duplicates.values()):
        problems["DUPLICATE"] = sum(n - 1 for n in duplicates.values())
    return {
        "total": len(latest),
        "complete": statuses["SUCCEEDED"],
        "partial": statuses["PARTIAL_SUCCESS"],
        "failed": statuses["FAILED"],
        "pending": pending,
        "issues": [{"code": c, "count": n} for c, n in problems.most_common()],
    }


def history(op, run):
    return op.query(
        """SELECT q.id,q.unit_id,q.issue,q.severity,q.claimed_by,q.state,q.revision,q.created_at,
       v.payload,coalesce(h.records,'[]') AS history FROM parse_review q
       JOIN work_unit w ON w.id=q.work_id AND q.result_id=w.accepted_result_id
       LEFT JOIN content_unit_version v ON q.unit_id=v.id
       LEFT JOIN LATERAL (SELECT jsonb_agg(jsonb_build_object('action',p.action,'text',p.body,
       'reason',p.reason,'created_at',p.created_at,'unit_id',p.unit_id,'author',a.display_name)
       ORDER BY p.revision) records FROM parse_history p JOIN case_member m ON m.id=p.author_id
       JOIN firm_member f ON f.id=m.membership_id JOIN account a ON a.id=f.account_id
       WHERE p.review_id=q.id) h ON true WHERE q.run_id=:r ORDER BY w.shard,
       (v.payload->>'order')::int, q.created_at,q.id""",
        r=run.id,
    )


def unit_record(row, op):
    u = row.payload
    return {
        "id": str(row.unit_id),
        "kind": u["content_kind"],
        "text": u["quote"],
        "location": u["location"],
        "quality": restrict_attachments(u["checks"], op.docs),
        "candidates": u["candidates"],
    }


def reading_passages(units, issues):
    """阅读稿按已核文字重排，原文上的风险不能被改字消除。"""
    from .passages import passages

    original = passages(units, issues)
    reading = []
    for u in units:
        corrected = next(
            (v["text"] for v in reversed(u["review"]["history"]) if v["action"] == "ACCEPT"),
            "",
        )
        reading.append({**u, "text": corrected} if corrected and corrected != u["text"] else u)
    if all(a is b for a, b in zip(units, reading, strict=True)):
        return original
    previous = {p["id"]: (p, g["risks"]) for g in original for p in g["parts"]}
    result = passages(reading, issues)
    for group in result:
        risks = dict.fromkeys(group["risks"])
        for part in group["parts"]:
            old, reasons = previous[part["id"]]
            risks.update(dict.fromkeys(reasons))
            if not old["eligible"]:
                part["eligible"] = False
        group["risks"] = list(risks)
        if risks:
            for part in group["parts"]:
                if part["status"] == "OPEN":
                    part["eligible"] = False
    return result


def review_holds(op, key):
    """load 按决定时间倒序加载。建议不能抹掉律师的暂缓、待补或退回。"""
    decisions = {}
    for row in op.rows.values():
        if (
            row["kind"] == "review"
            and row.get("topic") == "校对"
            and row["items"] == [key]
            and row["current"]
            and row["state"] in ("暂缓", "待补", "退回", "纳入")
        ):
            decisions.setdefault(row["unit_id"], row["state"])
    return {uid: d for uid, d in decisions.items() if d != "纳入"}


def read_segments(op, run):
    key = str(run.item_id)
    units, issues = [], []
    for row in history(op, run):
        owner = row.claimed_by if held(op, row, op.raw[key]) else None
        review = {
            "id": row.id,
            "revision": row.revision,
            "status": row.state,
            "claimed_by": owner,
            "mine": owner == op.viewer,
            "history": row.history,
        }
        if row.issue:
            issues.append(dict(row.issue, id=str(row.id), review=review))
        else:
            units.append(dict(**unit_record(row, op), review=review))
    sections = reading_passages(units, issues)
    holds = review_holds(op, key)
    included = {
        uid
        for row in op.rows.values()
        if row["kind"] == "material"
        and row["current"]
        and not row["impact"]
        and row["items"] == [key]
        for uid in row["units"]
    }
    for group in sections:
        for part in group["parts"]:
            uid = part.get("accepted_id")
            hold = holds.get(uid) or holds.get(part["id"])
            if hold:
                part.update(review_decision=hold, blocked=True, eligible=False)
            if uid:
                record = op.rows.get(uid)
                part["included"] = uid in included
                if not record or not record["current"] or record["impact"] or part["included"]:
                    part["eligible"] = False
    return {"units": units, "issues": issues, "passages": sections}


def detail(op):
    run = current(op, op.target)
    key = str(run.item_id)
    doc = op.docs[key]
    view = read_segments(op, run)
    units = view["units"]
    failed = (
        op.query(
            "SELECT part FROM work_unit WHERE run_id=:r AND state='FAILED' ORDER BY shard", r=run.id
        )
        .scalars()
        .all()
    )
    result = dict(
        **summary(op, run),
        **view,
        item_revision=doc["revision"],
        source_revision=run.source_revision,
        name=doc["original_name"],
        ext=doc["detected_type"],
        failed_parts=failed,
        relations=[],
    )
    if op.manager:
        from .semantic_budget import run_usage
        from .semantic_view import notes_for

        if can_control(op, run) and str(run.file_version_id) == str(doc["file_version_id"]):
            result["semantic_usage"] = run_usage(op.db, op.case, run)
            result["semantic_notes"] = (
                notes_for(op.db, run, result)
                if run.member_id == op.viewer and run.unexpired
                else []
            )
        result["usage"] = [
            dict(row)
            for row in op.query(
                """SELECT capability,model,mode,
         count(*) AS calls,sum(elapsed_ms) AS elapsed_ms FROM invocation_log
         WHERE run_id=:r GROUP BY capability,model,mode""",
                r=run.id,
            ).mappings()
        ]
        result["estimated_cost"] = "0"
        result["actual_cost"] = "0" if run.profile == parse_jobs.PROFILE else None
    if units:
        own = {u["id"] for u in units}
        result["relations"] = [
            c for c in links(op, list(groups_for_case(op))) if own.intersection(c["unit_ids"])
        ]
    return result


def links(op, groups):
    """只使用本次返回的片段重建候选。引用集变化会产生新的待核编号。"""
    from uuid import uuid5

    from .parsing_relations import compare_units

    sources = {u["id"]: g for g in groups for u in g["units"]}
    saved = {
        r["chain"]: r
        for r in op.rows.values()
        if r["kind"] == "review" and r.get("topic") == "关联核对" and r["current"]
    }
    matched = set()
    for suggestion in compare_units(groups):
        ids = suggestion["unit_ids"]
        if not set(ids) <= sources.keys():
            continue
        items = [sources[i]["item_id"] for i in ids]
        run_ids = [sources[i]["run_id"] for i in ids]
        pair = tuple(sorted(items))
        proposals = [suggestion]
        if pair not in matched:
            matched.add(pair)
            proposals.extend(
                [
                    {
                        "kind": "MATERIAL_ORIGIN",
                        "unit_ids": ids,
                        "label": "材料来源待核",
                        "detail": "核对两件材料是否来自同一次形成或交付。保留各自收件记录。",
                    },
                    {
                        "kind": "INFORMATION_ORIGIN",
                        "unit_ids": ids,
                        "label": "信息来源待核",
                        "detail": "核对两处叙述是否转述自同一信息来源，单独记录判断。",
                    },
                ]
            )
        for link in proposals:
            kind = link["kind"]
            value = dict(link, item_ids=items, run_ids=run_ids)
            if kind in ("IDENTITY", "MATERIAL_ORIGIN", "INFORMATION_ORIGIN"):
                key = str(uuid5(op.cid, kind + "|" + ",".join(sorted(ids))))
                prior = saved.get(key)
                action = "verify_fact" if kind == "IDENTITY" else "confirm_origin"
                value.update(
                    id=key,
                    revision=prior["revision"] if prior else 0,
                    reason=prior["reason"] if prior else None,
                    status=prior["state"] if prior else "CANDIDATE",
                    can_decide=all(action in op.rights[i] for i in items)
                    and all(op.docs[i]["source_check"] == "CHECKED" for i in items)
                    and op.case.status == "办理中",
                )
            yield value


def groups_for_case(op):
    seen = set()
    for run in op.query(RUNS + " ORDER BY r.created_at DESC,r.id DESC"):
        key = str(run.item_id)
        if key in seen:
            continue
        seen.add(key)
        if (
            run.superseded
            or not visible(op, key)
            or op.sources.get(key) != run.source_revision
            or op.docs[key]["source_check"] != "CHECKED"
            or run.state in ("CANCELLED", "BLOCKED")
        ):
            continue
        yield {
            "item_id": key,
            "run_id": str(run.id),
            "units": [unit_record(row, op) for row in history(op, run) if row.unit_id],
        }


def decide_link(op):
    fields(op.body, ["decision", "reason"])
    decision = op.body["decision"]
    check(decision in ("CONFIRMED", "REJECTED"))
    reason = string(op.body["reason"], 500)
    candidate = next(
        (x for x in links(op, list(groups_for_case(op))) if x.get("id") == str(op.target)), None
    )
    if not candidate:
        raise Problem(404)
    if not candidate["can_decide"]:
        denied()
    op.match(candidate["revision"])
    if candidate["status"] == decision:
        conflict()
    tag = candidate["kind"]
    op.allowed(candidate["item_ids"], "verify_fact" if tag == "IDENTITY" else "confirm_origin")
    prior = next(
        (r for r in op.rows.values() if r["chain"] == str(op.target) and r["current"]), None
    )
    out = op.save(
        "review",
        decision,
        {
            "topic": "关联核对",
            "relation": tag,
            "references": candidate["unit_ids"],
            "reason": reason,
        },
        candidate["item_ids"],
        candidate["unit_ids"],
        prior=prior,
        chain=op.target,
        kind_label="关联核对",
    )
    if prior:
        impact(op, [prior["id"]], out["id"], "关联重新核对")
    return out


def versions(op):
    require(op, str(op.target))
    return {
        "runs": [
            summary(op, r)
            for r in op.query(RUNS + " AND p.item_id=:target ORDER BY r.created_at DESC")
        ]
    }


def media(op, data):
    key = str(op.target)
    op.allowed([key], ready=False)
    doc = op.raw[key]
    requested = op.ctx.request.query_params.get("file_version_id")
    if requested is not None and as_id(requested) != doc.file_version_id:
        raise Problem(404)
    if doc.detected_type not in parse_formats.MEDIA:
        raise Problem(404)
    if data is None:

        def fetch():
            raw = Vault(op.ctx.rt).read(doc.object_key, doc.object_version, doc.size_bytes)
            if len(raw) != doc.size_bytes or digest(raw) != doc.sha256:
                raise Problem(503)
            return (doc.file_version_id, raw)

        return Transfer(fetch)
    if isinstance(data, Problem):
        raise data
    if data[0] != doc.file_version_id:
        raise Problem(412)
    size = doc.size_bytes
    start, end = 0, size - 1
    span = op.ctx.request.headers.get("Range")
    headers = {"Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff"}
    op.meta["version"] = str(doc.file_version_id)
    if span is not None:
        m = re.fullmatch(r"bytes=([0-9]{0,15})-([0-9]{0,15})", span)
        if not m or not any(m.groups()):
            raise Problem(416)
        if m[1]:
            start = int(m[1])
            end = min(end, int(m[2])) if m[2] else end
        else:
            start = max(0, size - int(m[2]))
        if not 0 <= start <= end:
            raise Problem(416)
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    op.meta.update(start=start, end=end)
    return Response(
        data[1][start : end + 1],
        206 if span else 200,
        headers=headers,
        media_type={
            "wav": "audio/wav",
            "mp3": "audio/mpeg",
            "m4a": "audio/mp4",
            "mp4": "video/mp4",
        }[doc.detected_type],
    )


def held(op, rev, item):
    if rev.claimed_by is None:
        return False
    # 每次领取或提交都重查领取人当前的两个范围，交接不会沿用旧身份。
    return bool(
        op.query(
            """SELECT m.id FROM case_member m JOIN firm_member f ON f.id=m.membership_id
       JOIN account a ON a.id=f.account_id JOIN case_file c ON c.id=m.case_id
       WHERE m.case_id=:cid AND m.firm_id=:firm AND m.id=:owner AND m.active AND f.active AND a.active
       AND ((m.is_lead AND f.can_lead AND c.lead_id=f.id) OR
        EXISTS(SELECT 1 FROM case_grant g WHERE g.grantee_id=m.id AND g.state='active'
        AND g.valid_from<=:now AND g.valid_until>:now AND :level=ANY(g.levels)
        AND (g.scope_kind='case' OR EXISTS(SELECT 1 FROM grant_object o WHERE o.grant_id=g.id
        AND (o.item_id=:i OR o.task_id=:t)))
        HAVING bool_or(g.action='read_original') AND bool_or(g.action='edit_split'
          OR (m.case_role='counsel' AND g.action='verify_material'))))""",
            owner=rev.claimed_by,
            level=item.sensitivity,
            i=item.id,
            t=item.task_id,
        ).scalar()
    )


def accept(op, rev, key, value):
    if rev.unit_id:
        old = op.find(rev.unit_id, "unit", fresh=True)
        location = old["location"]
        anchor = op.query(
            "SELECT anchor_id FROM content_unit_version WHERE id=:i", i=rev.unit_id
        ).scalar_one()
        original = old["quote"]
        value = value or original
        source = "MANUAL"
    else:
        location = rev.issue.get("location", {})
        if not value or not location.get("type"):
            raise Problem(422, "BAD_REFERENCE")
        parse_jobs.position(location, op.raw[key].detected_type)
        anchor = parse_jobs.anchor(op.db, op.raw[key].id, location)
        original = ""
        old = None
        source = "SUPPLEMENT"
    payload = parse_jobs.payload(value, location, source, op.docs[key]["file_version_id"])
    payload["run_id"] = str(rev.run_id)
    if old:
        payload["order"] = old["order"]
        payload["content_kind"] = old["content_kind"]
    record = op.save(
        "unit",
        "人工核定",
        payload,
        [key],
        prior=old,
        chain=None if old else op.insert("content_unit", item_id=key),
        anchor_id=anchor,
    )
    if old and "".join(original.split()) != "".join(value.split()):
        impact(op, [old["id"]], record["id"], "原文已校正")
    op.query("UPDATE intake_item SET revision=revision+1 WHERE id=:i", i=key)
    return record["id"]


def review(op, action):
    rev = op.query("""SELECT q.* FROM parse_review q JOIN work_unit w ON q.work_id=w.id
       WHERE q.id=:target AND q.case_id=:cid AND q.firm_id=:firm AND w.accepted_result_id=q.result_id
       FOR UPDATE OF q""").first()
    if not rev:
        raise Problem(404)
    run = current(op, rev.run_id)
    key = str(run.item_id)
    if run.superseded:
        raise Problem(412)
    if op.sources.get(key) != run.source_revision:
        raise Problem(412)
    op.allowed([key])
    allowed = set(op.rights[key])
    if action == "decisions":
        require(op, key, "verify_material")
    elif action == "suggestions" or "verify_material" not in allowed:
        require(op, key, "edit_split")
    op.match(rev.revision)
    state = rev.state
    body = op.body
    fields(
        body,
        [],
        ["reason", "text", "decision"]
        if action == "decisions"
        else ["reason", "text"]
        if action == "suggestions"
        else [],
    )
    owner = rev.claimed_by if held(op, rev, op.raw[key]) else None
    reason = string(body["reason"], 500) if body.get("reason") else ""
    value = string(body["text"], 8000) if body.get("text") else ""
    if state in ("ACCEPT", "REJECT") or (owner and owner != op.viewer):
        conflict()
    unit = None
    if action == "claim":
        if owner:
            conflict()
        owner = op.viewer
    elif action == "release":
        if owner != op.viewer:
            conflict()
        owner = None
    elif action == "suggestions":
        if owner != op.viewer:
            conflict()
        check(bool(value))
        state = "SUGGESTED"
        owner = None
    else:
        state = body.get("decision")
        check(state in ("ACCEPT", "RETURN", "SUPPLEMENT", "REJECT") and bool(reason))
        if state == "ACCEPT":
            unit = accept(op, rev, key, value)
        owner = None
    op.insert(
        "parse_history",
        review_id=op.target,
        author_id=op.viewer,
        action=state if action == "decisions" else action.upper(),
        body=value,
        reason=reason,
        revision=rev.revision,
        unit_id=unit,
    )
    op.query(
        """UPDATE parse_review SET revision=revision+1,state=:state,claimed_by=:who,
       claimed_at=CASE WHEN CAST(:who AS uuid) IS NOT NULL THEN now() END WHERE id=:target""",
        state=state,
        who=owner,
    )
    op.meta.update(run_id=str(run.id), item_id=key, decision=state, unit_id=unit)
    return {"id": str(op.target), "revision": rev.revision + 1, "unit_id": unit}


def perform(op, action, data):
    op.prepare()
    if not op.db.scalar(parse_jobs.sql("SELECT to_regclass('public.parse_input') IS NOT NULL")):
        raise Problem(404)
    path = op.ctx.request.path_params
    op.target = as_id(path["id"]) if "id" in path else None
    if op.target:
        op.path += "/" + str(op.target)
    op.kind = "parsing"
    if action in ("submit", "retry", "cancel", "resume", "reparse"):
        manage(op.case)
    op.load()
    op.sources = {
        str(r.item_id): r.rev
        for r in op.query("""SELECT item_id,max(item_revision) rev
        FROM item_review WHERE firm_id=:firm AND case_id=:cid GROUP BY item_id""")
    }
    if op.writing:
        replay = op.replay()
        if replay:
            for i in replay["items"]:
                if not visible(op, i):
                    raise Problem(404)
                if not set(replay["rights"][i]) <= set(op.rights[i]):
                    denied()
                op.allowed([i])
                if op.sources.get(i) != replay["source"][i]:
                    raise Problem(412)
            return replay["receipt"]
    if action == "plan":
        from .directory import plan

        return plan(op, data)
    if action == "usage":
        return usage(op)
    if action == "options":
        return options(op)
    if action in ("batch", "health"):
        return runs(op)
    if action == "detail":
        return detail(op)
    if action == "versions":
        return versions(op)
    if action == "media":
        return media(op, data)
    if action == "submit":
        return submit(op)
    if action in ("retry", "cancel", "resume", "reparse"):
        return control(op, action)
    if action == "link":
        return decide_link(op)
    return review(op, action)


def serve(ctx, action, body=None, data=None):
    op = Workspace(ctx, "parse_" + action, body or {})
    try:
        with ctx.db.begin_nested():
            out = perform(op, action, data)
            if isinstance(out, Transfer):
                return out
            if op.writing:
                ctx.success_status = 202 if action == "submit" else 200
                if not op.replay():
                    op.meta.update(output=out["id"], revision=out.get("revision"))
                    op.record(
                        {
                            "items": sorted(op.used),
                            "receipt": out,
                            "rights": {i: op.rights[i] for i in op.used},
                            "source": {i: op.sources[i] for i in op.used},
                        }
                    )
                    auth.touch(ctx)
            else:
                op.record({})
            return out
    except Problem as exc:
        if hasattr(ctx, "identity"):
            op.record(error=exc)
        if exc.status == 416:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{op.raw[str(op.target)].size_bytes}"},
            )
        raise


async def plan_stream(request, finish):
    # 单请求内只保留最新计数。耗时的模型和第二次核权在工作线程执行。
    latest = None

    def report(stage, done=0, total=0):
        nonlocal latest
        latest = (stage, done, total)

    request.state.directory_progress = report
    task = asyncio.create_task(asyncio.to_thread(finish))
    last = None
    try:
        while not task.done():
            current = latest
            if current and current != last:
                stage, done, total = current
                yield json.dumps({"stage": stage, "done": done, "total": total}) + "\n"
                last = current
            await asyncio.wait([task], timeout=0.25)
        response = task.result()
        # HTTP 头已发送，末行保留最终核权状态和原有错误协议。
        yield b'{"status":%d,"result":' % response.status_code + response.body + b"}\n"
    finally:
        task.cancel()


def register(app, execute):
    def read(name):
        def get(request: Request):
            first = execute(request, serve, name)
            if not isinstance(first, Transfer):
                return first
            try:
                data = first.perform()
            except Exception:  # noqa: BLE001 存储故障不暴露地址
                data = Problem(503)
            return execute(request, serve, name, None, data)

        return get

    def write(name):
        def post(request: Request, body: dict):
            return execute(request, serve, name, body)

        return post

    for route, name in (
        ("usage", "usage"),
        ("options", "options"),
        ("health", "health"),
        ("batches/{id}", "batch"),
        ("runs/{id}", "detail"),
        ("items/{id}/versions", "versions"),
        ("items/{id}/media", "media"),
    ):
        app.get(BASE + route, name="parse_" + name)(read(name))
    @app.post(BASE + "plan", name="parse_plan")
    def plan(request: Request, body: dict):
        first = execute(request, serve, "plan", body)
        if not isinstance(first, Transfer):
            return first
        if request.headers.get("accept") == "application/x-ndjson":
            return StreamingResponse(
                plan_stream(request, lambda: complete_plan(request, body, first)),
                media_type="application/x-ndjson",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        return complete_plan(request, body, first)

    def complete_plan(request, body, first):
        try:
            result = first.perform()
        except Exception:  # noqa: BLE001 模型错误不返回原文
            result = Problem(503)
        return execute(request, serve, "plan", body, result)

    app.post(BASE + "batches", name="parse_submit")(write("submit"))
    for name in ("retry", "cancel", "resume", "reparse"):
        app.post(BASE + "runs/{id}/" + name, name="parse_" + name)(write(name))
    for name in ("claim", "release", "suggestions", "decisions"):
        app.post(BASE + "reviews/{id}/" + name, name="parse_" + name)(write(name))
    app.post(BASE + "relations/{id}/decisions", name="parse_link")(write("link"))
