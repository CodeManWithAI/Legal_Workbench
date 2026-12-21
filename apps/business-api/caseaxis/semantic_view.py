"""只读获准运行的初始解析结果，候选与原文分表保存。"""

from types import SimpleNamespace

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import parse_routes, semantic_input, semantic_policy


def load(db, run):
    if run.state != "SUCCEEDED" or getattr(run, "superseded", False):
        return None
    op = SimpleNamespace(query=lambda sql, **params: db.execute(text(sql), params), docs={})
    units, issues = [], []
    for row in parse_routes.history(op, run):
        if row.state != "OPEN" or row.history or row.claimed_by or row.revision != 1:
            return None
        review = {"status": row.state, "revision": row.revision, "history": []}
        if row.issue:
            issues.append(dict(row.issue, review=review))
        else:
            units.append(dict(parse_routes.unit_record(row, op), review=review))
    if not units:
        return None
    return {
        "id": str(run.id),
        "file_version_id": str(run.file_version_id),
        "item_id": str(run.item_id),
        "source_revision": run.source_revision,
        "units": units,
        "issues": issues,
        "passages": parse_routes.reading_passages(units, issues),
    }


def _scope(run):
    return {
        "firm": run.firm_id,
        "cid": run.case_id,
        "run": run.id,
        "item": run.item_id,
        "version": run.file_version_id,
        "model": semantic_policy.MODEL,
    }


_JOB = """ j.firm_id=:firm AND j.case_id=:cid AND j.run_id=:run AND j.item_id=:item
            AND j.file_version_id=:version AND j.state='SETTLED' AND j.model=:model """


def _valid(note, current):
    row = current.get(tuple(note["ids"]))
    return bool(
        row
        and row["versions"] == note["versions"]
        and note["summary"]["excerpt"] == row["text"]
        and (not note["related_ids"] or tuple(note["related_ids"]) in current)
    )


def save(db, run, job_id, notes):
    """由调度器在结算事务中调用，重放同一批次不增加候选。"""
    if not notes:
        return 0
    view = load(db, run)
    if not view:
        return 0
    current = {tuple(s["ids"]): s for s in semantic_input.collect(view)}
    if not all(_valid(n, current) for n in notes):
        return 0
    params = dict(_scope(run), job=job_id)
    if not db.scalar(
        text("SELECT j.id FROM semantic_job j WHERE " + _JOB + " AND j.id=:job FOR UPDATE"), params
    ):
        return 0
    if db.scalar(text("SELECT 1 FROM semantic_candidate WHERE job_id=:job"), params):
        return 0
    db.execute(
        text("""INSERT INTO semantic_candidate
            (firm_id,case_id,job_id,source_id,category,model,coverage,candidate)
            VALUES (:firm,:cid,:job,:source,:kind,:model,'PASSAGE',:note)"""),
        [dict(params, source=n["ids"][0], kind=n["kind"], note=Jsonb(n)) for n in notes],
    )
    return len(notes)


def notes_for(db, run, view):
    if (
        run.state != "SUCCEEDED"
        or run.superseded
        or not db.scalar(text("SELECT to_regclass('public.semantic_candidate') IS NOT NULL"))
    ):
        return []
    rows = db.execute(
        text(
            """SELECT c.source_id,c.candidate FROM semantic_candidate c
            JOIN semantic_job j ON j.id=c.job_id AND j.case_id=c.case_id AND j.firm_id=c.firm_id
            JOIN semantic_policy p ON p.id=j.policy_id AND p.revoked_at IS NULL AND p.enabled
            WHERE c.model=:model AND """
            + _JOB
        ),
        _scope(run),
    ).all()
    if not rows:
        return []
    current = {tuple(s["ids"]): s for s in semantic_input.collect(view)}
    return [n for uid, n in rows if str(uid) == n["ids"][0] and _valid(n, current)]
