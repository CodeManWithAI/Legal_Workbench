"""业务取件、租约、验收结果与计量。子进程仅得到单一已授权版本的字节。"""

import asyncio
import base64
import json
import logging
import math
import os
import re
import subprocess
import time
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text as sql

from . import ai, ai_billing, ai_dispatch, parse_formats, parse_limits, parse_quality
from .ai_bridge import capacity
from .operations import conflict, digest
from .organization import check
from .protocol import Problem
from .runtime import ROOT
from .vault import Vault
from .vault import digest as sha256

PROFILE = "local-v1"


def schedule(db, run, ext, part, index, hash_value, upstream=None, seconds=None, location=None):
    params = {
        "r": run.id,
        "ext": ext,
        "part": part,
        "n": index,
        "stage": "PROBE" if not upstream else "PARSE",
        "pool": "parse:asr" if ext in parse_formats.MEDIA else "parse:ocr",
        "d": digest([hash_value, PROFILE, part]),
        "parent": upstream,
    }
    unit = db.scalar(
        sql("""INSERT INTO work_unit(run_id,stage,shard,part,pool,priority,mandatory,state)
       VALUES(:r,:stage,:n,:part,:pool,1,true,'QUEUED') RETURNING id"""),
        params,
    )
    db.execute(
        sql("""INSERT INTO work_input(unit_id,run_id,position,digest,upstream_id)
                     VALUES(:u,:r,0,:d,:parent)"""),
        dict(params, u=unit),
    )
    model = "media-parser" if ext in parse_formats.MEDIA else "document-parser"
    component = db.scalar(
        sql("""SELECT id FROM component_version WHERE model=:name
         AND version=:v AND environment='local'"""),
        {"name": model, "v": PROFILE},
    )
    if not component:
        db.execute(
            sql("""INSERT INTO component_version(model,version,environment,tariff)
             VALUES(:name,:v,'local','{}') ON CONFLICT DO NOTHING"""),
            {"name": model, "v": PROFILE},
        )
        component = db.scalar(
            sql("""SELECT id FROM component_version WHERE model=:name
         AND version=:v AND environment='local'"""),
            {"name": model, "v": PROFILE},
        )
    timeout = (
        180
        if ext == "doc"
        else (
            (180 if not upstream else min(3600, int(seconds * 1.5 + 60)) if seconds else 90)
            if ext in parse_formats.MEDIA
            else 90
        )
    )
    db.execute(
        sql("""INSERT INTO execution_binding(unit_id,component_id,policy,limits)
             VALUES(:u,:c,'local-only',:limits)"""),
        {
            "u": unit,
            "c": component,
            "limits": Jsonb(
                {"timeout": timeout, "seconds": seconds, "retries": 2, "location": location}
            ),
        },
    )


def create(op, batch, key, previous, profile=PROFILE):
    item = op.raw[key]
    run = op.query(
        """INSERT INTO ai_run(firm_id,case_id,member_id,actor_id,purpose,input_version,total,state)
              VALUES(:firm,:cid,:viewer,:mid,'PARSING',:rev,1,'PENDING') RETURNING *""",
        rev=item.revision,
    ).one()
    op.insert(
        "parse_input",
        batch_id=batch,
        run_id=run.id,
        item_id=key,
        file_version_id=item.file_version_id,
        source_revision=op.sources[key],
        sha256=item.sha256,
        sensitivity=item.sensitivity,
        previous_id=previous.id if previous else None,
        profile=profile,
    )
    from .semantic_budget import task_limit

    limit = 0 if previous else task_limit(op.db, run, item)
    if not ai_billing.reserve(op.db, run, 0, defaults=(0, 0, limit), key=run.id):
        conflict()
    schedule(op.db, run, item.detected_type, "probe", 0, item.sha256)
    ai.enqueue(op.db, run.id)
    return ai.change(op.db, run.id, "QUEUED")


def valid_input(db, run):
    return db.execute(
        sql("""SELECT p.profile,p.case_id,i.id,i.sensitivity,i.sha256,i.size_bytes,i.file_version_id,a.object_key,a.object_version,
        v.detected_type AS ext FROM parse_input p JOIN intake_item i ON i.id=p.item_id
        JOIN file_version v ON v.id=p.file_version_id AND i.file_version_id=v.id
        JOIN object_asset a ON a.file_version_id=v.id AND a.scan_state='ACCEPTED'
        JOIN intake_submission s ON s.id=i.submission_id AND s.state='submitted'
        JOIN item_review h ON h.item_id=i.id AND h.item_revision=p.source_revision
        JOIN parse_batch batch ON batch.id=p.batch_id
        WHERE p.run_id=:r AND (p.profile=:profile OR (NOT batch.local_only AND i.sensitivity='L1'
        AND p.profile IN ('mineru-cloud','mineru-manual','mineru-hybrid','omni-cloud','omni-manual','omni-hybrid'))) AND i.state='ACCEPTED' AND i.blocked_at IS NULL
        AND i.source_check='CHECKED' AND h.decision='CHECKED' AND i.sha256=p.sha256
        AND v.sha256=p.sha256 AND i.size_bytes=v.size_bytes AND i.sensitivity=p.sensitivity
        AND NOT EXISTS(SELECT 1 FROM item_review later WHERE later.item_id=i.id
         AND later.item_revision>p.source_revision)"""),
        {"r": run.id, "profile": PROFILE},
    ).first()


def position(loc, ext):
    check(isinstance(loc, dict))
    kind = loc.get("type")

    def integer(key, low=1, high=2**31 - 1):
        return type(loc.get(key)) == int and low <= loc[key] <= high

    def rect():
        x, y, w, h = [loc.get(k) for k in ("x", "y", "w", "h")]
        check(
            all(type(t) in (float, int) and math.isfinite(t) and 0 <= t <= 1 for t in (x, y, w, h))
        )
        check(w > 0 and h > 0 and x + w <= 1.000001 and y + h <= 1.000001)

    if kind == "page":
        check(ext in parse_formats.LEGACY and integer("page", 1, 300 if ext == "pdf" else 1))
        rect()
    elif kind == "text":
        check(
            ext == "txt"
            and integer("line")
            and integer("start", 0)
            and integer("end", loc["start"] + 1)
        )
    elif kind == "paragraph":
        check(
            ext in ("doc", "docx")
            and (
                integer("paragraph") or (integer("table") and integer("row") and integer("column"))
            )
        )
    elif kind == "cell":
        check(
            ext == "xlsx"
            and isinstance(loc.get("sheet"), str)
            and bool(loc["sheet"])
            and integer("row", 1, 1048576)
            and integer("column", 1, 16384)
            and re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", loc.get("cell", ""))
        )
    elif kind == "message":
        check(
            ext == "json"
            and bool(loc.get("message_id"))
            and integer("order")
            and bool(loc.get("conversation"))
        )
    elif kind in ("audio", "video"):
        check(
            ext in parse_formats.MEDIA
            and integer("start_ms", 0)
            and integer("end_ms", loc["start_ms"] + 1, 3600000)
        )
        if kind == "video":
            check(ext == "mp4")
            if "x" in loc:
                rect()
    else:
        raise Problem(422, "BAD_REFERENCE")


def anchor(db, item, loc):
    page = loc["type"] == "page"
    return db.scalar(
        sql("""INSERT INTO source_anchor(firm_id,case_id,item_id,file_version_id,
      page_no,region,rotation,location) SELECT firm_id,case_id,id,file_version_id,:p,:box,:rotation,:loc
      FROM intake_item WHERE id=:i RETURNING id"""),
        {
            "i": item,
            "p": loc["page"] if page else None,
            "box": Jsonb([loc[k] for k in ("x", "y", "w", "h")]) if page else None,
            "rotation": loc.get("rotation", 0),
            "loc": Jsonb(loc),
        },
    )


def payload(value, loc, source, version):
    page = loc["type"] == "page"
    return {
        "quote": value,
        "page": loc["page"] if page else None,
        "box": [loc[k] for k in ("x", "y", "w", "h")] if page else None,
        "rotation": loc.get("rotation", 0),
        "location": loc,
        "order": 0,
        "source": source,
        "file_version_id": str(version),
        "quality": "待核" if source == "AUTO" else "清晰",
    }


def validate(output, item, job):
    check(isinstance(output, dict))
    parts = output.get("parts", [])
    check(isinstance(parts, list) and len(parts) <= 1000)
    check(
        all(
            isinstance(p, str) and 0 < len(p) <= 120 and p != "probe" and "\x00" not in p
            for p in parts
        )
    )
    check(len(parts) == len(set(parts)) and (not parts or job.stage == "PROBE"))
    positions = output.get("part_locations", {})
    check(isinstance(positions, dict))
    for name, loc in positions.items():
        check(name in parts and item.ext in parse_formats.MEDIA)
        position(loc, item.ext)
        check(loc["type"] in ("audio", "video"))
        check(type(loc.get("track")) is int and loc["track"] >= 0)
        prefix = "a" if loc["type"] == "audio" else "v"
        check(name.split("_")[:3] == [prefix, str(loc["start_ms"]), str(loc["end_ms"])])
    seconds = output.get("part_seconds", {})
    check(
        isinstance(seconds, dict)
        and all(
            k in parts and type(v) in (float, int) and 0 < v <= 3600 for k, v in seconds.items()
        )
    )
    for name in ("units", "issues"):
        values = output.get(name, [])
        check(
            isinstance(values, list)
            and len(values) <= 10000
            and all(isinstance(u, dict) for u in values)
        )
    for u in output.get("units", []):
        position(u.get("location"), item.ext)
        if job.part.isdigit() and item.ext == "pdf":
            check(u["location"]["page"] == int(job.part))
        check(
            isinstance(u.get("text"), str)
            and 0 < len(u["text"]) <= 8000
            and "\x00" not in u["text"]
        )
        check(isinstance(u.get("kind"), str) and re.fullmatch("[A-Z_]{1,48}", u["kind"]))
        check(isinstance(u.get("quality", {}), dict) and isinstance(u.get("candidates", []), list))
        q = u.get("quality", {})
        if q.get("confidence") is not None:
            check(type(q["confidence"]) in (float, int) and 0 <= q["confidence"] <= 1)
        for c in u.get("candidates", []):
            check(isinstance(c, dict))
            if "start" in c or "end" in c:
                check(
                    type(c.get("start")) == int
                    and type(c.get("end")) == int
                    and 0 <= c["start"] < c["end"] <= len(u["text"])
                )
    for issue in output.get("issues", []):
        check(
            isinstance(issue.get("code"), str) and re.fullmatch("[A-Za-z0-9_]{1,80}", issue["code"])
        )
        check(
            issue.get("severity") in ("BLOCK", "SERIOUS", "NORMAL", "INFO")
            and isinstance(issue.get("detail"), str)
            and len(issue["detail"]) <= 1000
            and isinstance(issue.get("location", {}), dict)
        )
    if not any(output.get(k) for k in ("units", "issues", "parts")):
        output["issues"] = [
            {
                "code": "NO_TEXT",
                "detail": "未识别到可用内容，请对照原件。",
                "severity": "BLOCK",
                "location": {},
            }
        ]


def publish(db, run, job, item, output, result_id):
    args = {
        "f": run.firm_id,
        "c": run.case_id,
        "r": run.id,
        "w": job.id,
        "i": item.id,
        "result": result_id,
    }
    review = sql("""INSERT INTO parse_review(firm_id,case_id,run_id,work_id,result_id,unit_id,issue,severity)
             VALUES(:f,:c,:r,:w,:result,:unit,:issue,:severity)""")
    for index, u in enumerate(output.get("units", [])):
        loc = u["location"]
        aid = anchor(db, item.id, loc)
        value = payload(u["text"], loc, "AUTO", str(item.file_version_id))
        quality = u.get("quality", {})
        value.update(
            order=job.shard * 10000 + index,
            content_kind=u["kind"],
            checks=quality,
            candidates=u.get("candidates", []),
            run_id=str(run.id),
        )
        version = db.scalar(
            sql("""WITH parent AS (INSERT INTO content_unit(firm_id,case_id,item_id)
              VALUES(:f,:c,:i) RETURNING id)
              INSERT INTO content_unit_version(firm_id,case_id,chain_id,state,payload,items,deps,
                 anchor_id,run_id,work_id,result_id)
              SELECT :f,:c,id,'自动待核',:payload,ARRAY[CAST(:i AS uuid)],'{}',:a,:r,:w,:result
              FROM parent RETURNING id"""),
            dict(args, a=aid, payload=Jsonb(value)),
        )
        serious = any(
            c.get("kind") in ("AMOUNT", "DATE", "NEGATION", "ACCOUNT", "IDENTITY")
            for c in value["candidates"]
        )
        db.execute(
            review,
            dict(args, unit=version, issue=None, severity="SERIOUS" if serious else "NORMAL"),
        )
    for issue in output.get("issues", []):
        db.execute(review, dict(args, unit=None, issue=Jsonb(issue), severity=issue["severity"]))
    parts = output.get("parts", [])
    if parts:
        db.execute(sql("UPDATE ai_run SET total=total+:n WHERE id=:r"), dict(args, n=len(parts)))
        for n, part in enumerate(parts, 1):
            schedule(
                db,
                run,
                item.ext,
                part,
                n,
                item.sha256,
                job.id,
                output.get("part_seconds", {}).get(part),
                output.get("part_locations", {}).get(part),
            )
        ai.enqueue(db, run.id)


def claim(rt):
    with rt.db.begin() as db:
        if not db.scalar(sql("SELECT to_regclass('public.parse_input') IS NOT NULL")):
            return None
        for lease in db.scalars(
            sql("""SELECT a.lease_id FROM work_attempt a JOIN work_unit w ON w.id=a.unit_id
             JOIN parse_input p ON w.run_id=p.run_id WHERE ended_at IS NULL AND lease_until<=clock_timestamp()
             ORDER BY lease_until LIMIT 8""")
        ).all():
            finish(db, lease, error="TIMEOUT", expired=True)
        # 本地调度仅投递本域的工作标识。跨域投递永远不进入合成队列。
        db.execute(
            sql("""UPDATE ai_outbox o SET state='relayed' FROM work_unit w
           JOIN parse_input p ON p.run_id=w.run_id WHERE w.id=o.unit_id AND o.generation=w.active_attempt_no+1
           AND w.state='QUEUED' AND o.state='ready' AND o.due_at<=clock_timestamp()""")
        )
        return ai_dispatch.claim(
            db, slots=2, coordinator=lambda n, a: capacity(rt, n, a), parsing=True
        )


def lock(db, lease, expired=False):
    cid = db.scalar(
        sql("""SELECT p.case_id FROM parse_input p JOIN work_unit w ON w.run_id=p.run_id
             JOIN work_attempt a ON a.unit_id=w.id WHERE a.lease_id=:l"""),
        {"l": lease},
    )
    if not cid:
        return None, None
    db.execute(sql("SELECT id FROM case_file WHERE id=:c FOR NO KEY UPDATE"), {"c": cid})
    run, job = ai_dispatch.current(db, lease)
    if not job or job.expired != expired or not ai_dispatch.guard(db, run):
        return None, None
    return run, job


def begin(db, lease):
    run, job = lock(db, lease)
    if not job or job.phase != "CLAIMED":
        return
    item = valid_input(db, run)
    args = {"r": run.id, "u": job.id, "a": job.attempt, "ext": item.ext}
    if len(ai_billing.accounts(db, run)) != 3:
        conflict()
    row = db.execute(
        sql("""SELECT b.component_id,c.model,b.limits FROM execution_binding b
       JOIN component_version c ON c.id=b.component_id AND c.environment='local'
       WHERE b.unit_id=:u AND b.policy='local-only'"""),
        args,
    ).one()
    db.execute(sql("UPDATE work_attempt SET state='STARTED' WHERE id=:a"), args)
    db.execute(sql("UPDATE work_unit SET sends=sends+1 WHERE id=:u"), args)
    db.execute(
        sql("""INSERT INTO invocation_log(run_id,unit_id,attempt_id,component_id,
       model,mode,capability,outcome,sent_at) VALUES(:r,:u,:a,:component,:model,
       'local',:ext,'started',clock_timestamp())"""),
        dict(args, component=row.component_id, model=row.model),
    )
    attachments = []
    if item.ext == "json":
        attachments = [
            str(k)
            for k in db.scalars(
                sql("""SELECT i.id FROM intake_item i JOIN
           intake_submission b ON b.id=i.submission_id AND b.state='submitted'
           WHERE i.case_id=:c AND i.firm_id=:f AND i.state='ACCEPTED' AND i.source_check='CHECKED'
           AND i.blocked_at IS NULL AND i.id<>:i"""),
                {"c": run.case_id, "f": run.firm_id, "i": item.id},
            )
        ]
    return item, job.part, row.limits["timeout"], attachments


def meter(db, run, job, reason, out):
    metrics = {"calls": 1, "texts": len(out.get("units", []))}
    if any(u.get("location", {}).get("type") == "page" for u in out.get("units", [])):
        metrics["pages"] = 1
    seconds = db.scalar(
        sql("SELECT limits->>'seconds' FROM execution_binding WHERE unit_id=:u"), {"u": job.id}
    )
    if seconds:
        metrics["seconds"] = float(seconds)
    call = db.scalar(
        sql("""UPDATE invocation_log SET outcome=:outcome,finished_at=clock_timestamp(),
      elapsed_ms=GREATEST(0,extract(epoch FROM clock_timestamp()-sent_at)*1000)::int,
      usage=:usage,error_code=:reason WHERE attempt_id=:a AND finished_at IS NULL RETURNING call_key"""),
        {
            "a": job.attempt,
            "usage": Jsonb(metrics),
            "outcome": "failed" if reason else "ok",
            "reason": reason,
        },
    )
    if call:
        for k, v in metrics.items():
            ai_billing.entry(db, run.id, f"{call}:{k}", "usage", call=call, meter=k, qty=v)


def finish(db, lease, output=None, error=None, expired=False):
    run, job = lock(db, lease, expired)
    if not job or (job.phase != "STARTED" and not expired):
        return False
    if error == "TOOL_UNAVAILABLE":
        # 只暂停本件。保留已完成单元，不产生可以被误认作有效文本的失败快照。
        paused = ai.stop(db, run, "BLOCKED", error)
        ai.audit(db, paused, "parse_progress", uuid4())
        return True
    item = valid_input(db, run)
    output = output or {}
    if not error:
        try:
            validate(output, item, job)
            parse_quality.inspect(output, item)
            if any(v["code"] == "TIMEOUT" for v in output.get("issues", [])):
                error = "TIMEOUT"
        except (Problem, ValueError, TypeError, KeyError, OverflowError):
            output = {}
            error = "INVALID_RESULT"
    retry = item.profile == PROFILE and error in ("TIMEOUT", "TEMPORARY") and job.active_attempt_no - job.retry_base < 3
    if error and not retry and not output.get("issues"):
        frozen = db.scalar(
            sql("SELECT limits->'location' FROM execution_binding WHERE unit_id=:u"),
            {"u": job.id},
        )
        output = {
            "issues": [
                {
                    "code": error,
                    "severity": "BLOCK",
                    "location": {**(frozen or {}), "part": job.part},
                    "detail": "外部解析未完成，请核对服务状态和派发记录后再决定是否重新解析。"
                    if error.startswith("CLOUD_")
                    else "处理超时，请重试该片段"
                    if error == "TIMEOUT"
                    else "此片段暂时无法处理，请检查原件或稍后重试",
                }
            ]
        }
    issues = output.get("issues", [])
    failed = bool(error) or any(v["severity"] == "BLOCK" for v in issues)
    reason = error or ("QUALITY" if failed else None)
    state = "QUEUED" if retry else "FAILED" if failed else "SUCCEEDED"
    args = {"r": run.id, "u": job.id, "a": job.attempt, "reason": reason, "state": state}
    meter(db, run, job, reason, output)
    db.execute(
        sql("""UPDATE work_attempt SET state=:end,ended_at=clock_timestamp(),reason=:reason
                   WHERE id=:a"""),
        dict(args, end="FAILED" if failed else state),
    )
    db.execute(sql("UPDATE ai_outbox SET state='closed' WHERE unit_id=:u"), args)
    result = None
    if not retry:
        result = db.scalar(
            sql("""INSERT INTO work_result(unit_id,attempt_id,digest,execution_status,
          quality_status,uncovered) VALUES(:u,:a,:d,:state,:q,:problems) RETURNING id"""),
            dict(
                args,
                d=digest(output),
                q="REVIEW" if issues else "OK",
                problems=Jsonb([{"code": v["code"], "part": job.part} for v in issues]),
            ),
        )
        publish(db, run, job, item, output, result)
    db.execute(
        sql("""UPDATE work_unit SET state=:state,accepted_result_id=:result,
       finished_at=CASE WHEN :again THEN NULL ELSE clock_timestamp() END WHERE id=:u"""),
        dict(args, result=result, again=retry),
    )
    if retry:
        ai.enqueue(db, run.id)
    counts = dict(
        db.execute(
            sql("""SELECT state,count(*) FROM work_unit WHERE run_id=:r GROUP BY state"""), args
        ).all()
    )
    if retry:
        status = "RETRYING"
    elif counts.get("QUEUED") or counts.get("RUNNING"):
        status = "RUNNING"
    elif counts.get("FAILED"):
        status = (
            "PARTIAL_SUCCESS"
            if db.scalar(
                sql("""SELECT 1 FROM work_unit WHERE run_id=:r
             AND state='SUCCEEDED' AND stage='PARSE' LIMIT 1"""),
                args,
            )
            or db.scalar(sql("SELECT 1 FROM content_unit_version WHERE run_id=:r LIMIT 1"), args)
            else "FAILED"
        )
    else:
        status = "SUCCEEDED"
    if status in ai.FINAL:
        ai_billing.adjust(db, run, f"done:{run.revision}", "release")
    ai.audit(
        db,
        ai.change(db, run.id, status, reason or ("QUALITY" if counts.get("FAILED") else None)),
        "parse_progress",
        uuid4(),
    )
    return True


def invoke(rt, lease, work):
    item, part, timeout, attachments = work
    raw = Vault(rt).read(item.object_key, item.object_version, item.size_bytes)
    if len(raw) != item.size_bytes or sha256(raw) != item.sha256:
        return None, "HASH_MISMATCH"
    original = raw
    exe, script = parse_formats.executor(item.ext)
    gate = ROOT / "apps/model-gateway/gateway/local_parsing.py"
    if not exe.is_file() or not script.is_file() or not gate.is_file():
        return None, "TOOL_UNAVAILABLE"
    with rt.db.begin() as db:
        if not lock(db, lease)[1]:
            return None, "STALE"
    envelope = {
        "purpose": "PARSING",
        "lease": str(lease),
        "source": str(item.file_version_id),
        "level": item.sensitivity or "UNKNOWN",
        "part": part,
        "ext": item.ext,
        "digest": item.sha256,
        "budget": "0",
        "local_only": True,
        "expires": time.time() + ai_dispatch.LIFETIME,
    }
    payload_bytes = (
        json.dumps(envelope).encode("ascii")
        + b"\n"
        + (
            json.dumps(
                {
                    "ext": item.ext,
                    "data": base64.b64encode(raw).decode("ascii"),
                    "part": part,
                    "attachments": attachments,
                },
                separators=(",", ":"),
            ).encode("utf-8")
            + b"\n"
        )
    )
    with parse_limits.temporary(lease) as tmp:
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in (
                "SYSTEMROOT",
                "WINDIR",
                "PROGRAMFILES",
                "SYSTEMDRIVE",
                "PATH",
                "PATHEXT",
                "LANG",
                "COMSPEC",
            )
        }
        env.update(
            TEMP=tmp,
            TMP=tmp,
            HOME=tmp,
            USERPROFILE=tmp,
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            OMP_NUM_THREADS="2",
            OPENBLAS_NUM_THREADS="1",
        )
        with (
            subprocess.Popen(
                [str(exe), "-I", str(gate)],
                cwd=ROOT,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as proc,
            parse_limits.bounded(proc, timeout),
        ):
            end = time.monotonic() + timeout
            try:
                while True:
                    try:
                        raw, _ = proc.communicate(
                            payload_bytes, timeout=min(10, max(0.01, end - time.monotonic()))
                        )
                        break
                    except subprocess.TimeoutExpired:
                        payload_bytes = None
                        if not parse_limits.size_allowed(tmp):
                            return None, "TOOL_LIMIT"
                        if time.monotonic() >= end:
                            return None, "TIMEOUT"
                        with rt.db.begin() as db:
                            if not ai_dispatch.heartbeat(db, lease, parsing=True):
                                return None, "STALE"
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
    if proc.returncode or len(raw) > 32 * 1024**2 + 1:
        return None, "TOOL_ERROR"
    output = json.loads(raw)
    if item.profile != PROFILE and not output.get("parts"):
        from .parse_cloud import enhance
        return enhance(rt, lease, item, part, original, output)
    return output, ""


def process_one(rt):
    lease = claim(rt)
    if not lease:
        return False
    with rt.db.begin() as db:
        work = begin(db, lease)
    if not work:
        return True
    try:
        output, reason = invoke(rt, lease, work)
    except Exception as exc:  # noqa: BLE001 隔离工具故障，保留待恢复记录
        logging.getLogger("caseaxis").warning("解析工具未完成 %s", type(exc).__name__)
        output, reason = None, "TEMPORARY"
    with rt.db.begin() as db:
        finished = finish(db, lease, output, error=reason or None)
    if finished and not reason:
        from .semantic_dispatch import completed

        completed(rt, lease)
    return True


async def loop(rt):
    cleanup_due = 0
    while True:
        try:
            if parse_formats.enabled(rt) and time.monotonic() > cleanup_due:
                cleanup_due = time.monotonic() + 300
                await asyncio.to_thread(parse_limits.cleanup, rt)
            if parse_formats.enabled(rt) and await asyncio.to_thread(process_one, rt):
                continue
        except Exception as exc:  # noqa: BLE001 隔离工具故障，保留待恢复记录
            logging.getLogger("caseaxis").error("解析待恢复 %s", type(exc).__name__)
        await asyncio.sleep(2)
