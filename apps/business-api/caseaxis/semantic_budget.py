"""仅处理明确授权的新件。案件行锁串行化切换、累计核对和三层预占。"""

import os
from decimal import Decimal
from uuid import uuid4

from fastapi import Request
from sqlalchemy import text

from . import ai_billing as billing
from . import ai_dispatch
from .access import actor, manage, membership
from .operations import Operation, invalid
from .protocol import PREFIX, Problem
from .semantic_policy import Limits, Spend, review

PATH = PREFIX + "/cases/{case_id}/semantic-policy"


def ready(db):
    return bool(db.scalar(text("SELECT to_regclass('semantic_policy') IS NOT NULL")))


def enabled():
    return os.environ.get("CASEAXIS_EVIDENCE_CLOUD") == "hybrid-l1"


def task_limit(db, run, item):
    """仅初始化新任务，律所和案件账户仍由独立预算控制。"""
    if not enabled() or item.sensitivity != "L1" or not ready(db):
        return 0
    return (
        db.scalar(
            text("""SELECT least(p.item_limit,p.case_limit) FROM semantic_policy p
            JOIN intake_item t ON t.case_id=p.case_id AND t.firm_id=p.firm_id
            WHERE p.case_id=:cid AND p.firm_id=:firm AND p.member_id=:member
            AND p.enabled AND p.revoked_at IS NULL AND t.id=:item
            AND t.created_at>p.created_at AND t.sensitivity='L1'"""),
            {"cid": run.case_id, "firm": run.firm_id, "member": run.member_id, "item": item.id},
        )
        or 0
    )


def totals(db, cid, item=None):
    row = db.execute(
        text("""SELECT coalesce(sum(settled),0),
          coalesce(sum(reserved) FILTER (WHERE state IN ('RESERVED','PENDING')),0),
          coalesce(sum(reserved) FILTER (WHERE state='PENDING'),0)
          FROM semantic_job WHERE case_id=:cid
          AND (CAST(:item AS uuid) IS NULL OR item_id=CAST(:item AS uuid))"""),
        {"cid": cid, "item": item},
    ).one()
    return Spend(*row)


def current(db, cid):
    return db.execute(
        text("SELECT * FROM semantic_policy WHERE case_id=:cid AND revoked_at IS NULL"),
        {"cid": cid},
    ).one_or_none()


def view(db, case):
    p = current(db, case.id)
    limits = Limits(p.case_limit, p.item_limit) if p else Limits()
    spent = totals(db, case.id)
    preview = limits.preview(spent, spent, billing.CENT)
    return {
        "revision": p.revision if p else 0,
        "enabled": bool(p and p.enabled and p.member_id == case.member_id),
        "case_limit": str(limits.case),
        "item_limit": str(limits.item),
        "settled": str(spent.settled),
        "reserved": str(spent.reserved),
        "pending": str(spent.pending),
        "warning": preview["warning"],
        # 配置允许混合部署才显示可开启。实际发送前仍须重新核权、
        # 校验等级、费率和三层预算，查询本身不读取密钥或调用网关。
        "available": enabled(),
    }


def read(ctx, case_id):
    case = membership(ctx, actor(ctx), case_id, lock=True)
    manage(case)
    if not ready(ctx.db):
        raise Problem(503)
    return view(ctx.db, case)


def run_usage(db, case, run):
    """本地解析费用始终单列，重读复核页绝不估价或派发。"""
    if not ready(db):
        return None
    summary = view(db, case)
    row = db.execute(
        text("""SELECT coalesce(sum(settled),0) paid,
            coalesce(sum(reserved) FILTER (WHERE state IN ('RESERVED','PENDING')),0) held,
            coalesce(sum(reserved) FILTER (WHERE state='PENDING'),0) pending,
            count(*) FILTER (WHERE state='SETTLED') measured
            FROM semantic_job WHERE firm_id=:firm AND case_id=:cid AND run_id=:run"""),
        {"firm": run.firm_id, "cid": case.id, "run": run.id},
    ).one()
    return {
        "settled": str(row.paid),
        "reserved": str(row.held),
        "pending": str(row.pending),
        "case_used": str(Decimal(summary["settled"]) + Decimal(summary["reserved"])),
        "case_limit": summary["case_limit"],
        "warning": summary["warning"],
        "measured": row.measured,
        "enabled": summary["enabled"],
        "available": summary["available"],
    }


def save(ctx, case_id, body):
    op = Operation(ctx, "semantic_policy", body)
    try:
        op.bind(case_id)
        if not ready(ctx.db):
            raise Problem(503)
        replay = op.replay()
        if replay is not None:
            return replay
        old = current(ctx.db, op.cid)
        rev = old.revision if old else 0
        op.match(rev)
        if set(body) != {"enabled", "case_limit", "item_limit"}:
            invalid()
        enabled, case, item = review({**body, "level": "L1"})
        with ctx.db.begin_nested():
            op.query("""UPDATE semantic_policy SET revoked_at=clock_timestamp()
                        WHERE case_id=:cid AND revoked_at IS NULL""")
            op.query(
                """INSERT INTO semantic_policy
                (firm_id,case_id,revision,member_id,enabled,case_limit,item_limit,created_at)
                VALUES(:firm,:cid,:rev,:member,:enabled,:cap,:item,clock_timestamp())""",
                rev=rev + 1,
                member=op.case.member_id,
                enabled=enabled,
                cap=case,
                item=item,
            )
            answer = view(ctx.db, op.case)
            op.meta.update(before=rev, after=rev + 1, enabled=enabled)
            op.record(answer)
            return answer
    except Problem as error:
        if hasattr(ctx, "identity"):
            op.record(error=error)
        raise


def register(app, execute):
    @app.get(PATH)
    def get_policy(request: Request, case_id: str):
        return execute(request, read, case_id)

    @app.put(PATH)
    def put_policy(request: Request, case_id: str, body: dict):
        return execute(request, save, case_id, body)


def approved(db, run):
    if not ready(db):
        raise Problem(503)
    scope = {"firm": run.firm_id, "cid": run.case_id, "run": run.id}
    db.execute(
        text("""SELECT id FROM case_file WHERE firm_id=:firm AND id=:cid
                    FOR NO KEY UPDATE"""),
        scope,
    )
    row = db.execute(
        text("""
        SELECT p.*,i.item_id,i.file_version_id FROM semantic_policy p
        JOIN case_file c ON c.id=p.case_id AND c.firm_id=p.firm_id
        JOIN case_member m ON m.id=p.member_id AND m.membership_id=c.lead_id
        JOIN firm_member f ON f.id=m.membership_id
        JOIN parse_input i ON i.case_id=c.id
        JOIN intake_item t ON t.id=i.item_id
        JOIN ai_run r ON r.id=i.run_id AND r.member_id=m.id
        WHERE c.id=:cid AND c.firm_id=:firm AND i.run_id=:run
          AND p.enabled AND p.revoked_at IS NULL AND t.created_at>p.created_at
          AND i.sensitivity='L1' AND t.sensitivity='L1' AND i.previous_id IS NULL
          AND c.status='办理中' AND m.active AND m.is_lead AND f.active AND f.can_lead
          AND r.active AND r.state='SUCCEEDED' AND r.expires_at>clock_timestamp()
          AND r.purpose='PARSING' AND r.sample IS NULL AND t.file_version_id=i.file_version_id
          AND NOT EXISTS (SELECT 1 FROM parse_input n WHERE n.previous_id=r.id)
    """),
        scope,
    ).one_or_none()
    # 同本地解析一样，核对来源核验版本、隔离状态、文件摘要、账号及律所状态。
    if not row or ai_dispatch.eligible(db, run):
        raise Problem(403, "DENIED")
    return row


def reserve(db, run, digest, upper, defaults=None):
    p = approved(db, run)
    amount = billing.money(upper)
    if db.scalar(
        text("""SELECT id FROM semantic_job WHERE case_id=:cid
                  AND item_id=:item AND input_digest=:digest"""),
        {"cid": run.case_id, "item": p.item_id, "digest": digest},
    ):
        return None
    limits = Limits(p.case_limit, p.item_limit)
    if limits.preview(totals(db, run.case_id), totals(db, run.case_id, p.item_id), amount)[
        "blocked_by"
    ]:
        raise Problem(409, "QUOTA_EXCEEDED")
    key = uuid4()
    with db.begin_nested():
        if not billing.reserve(db, run, amount, mandatory=False, defaults=defaults, key=key):
            raise Problem(409, "QUOTA_EXCEEDED")
        db.execute(
            text("""INSERT INTO semantic_job
            (id,firm_id,case_id,policy_id,run_id,item_id,file_version_id,
            input_digest,reservation_key,state,reserved)
            VALUES (:id,:firm,:cid,:policy,:run,:item,:file,:digest,:id,'RESERVED',:amount)"""),
            {
                "id": key,
                "firm": run.firm_id,
                "cid": run.case_id,
                "policy": p.id,
                "run": run.id,
                "item": p.item_id,
                "file": p.file_version_id,
                "digest": digest,
                "amount": amount,
            },
        )
    return key


def check_job(db, run, job_id):
    p = approved(db, run)
    if not db.scalar(
        text("""SELECT 1 FROM semantic_job j WHERE j.id=:id AND j.run_id=:run
            AND j.policy_id=:policy AND j.state='RESERVED'
            AND (SELECT count(DISTINCT a.level) FROM budget_hold h
              JOIN budget_account a ON a.id=h.account_id
              WHERE h.run_id=j.run_id AND h.reservation_key=j.reservation_key
              AND h.remaining=j.reserved AND h.pending=0 AND a.firm_id=j.firm_id
              AND a.currency='CNY' AND a.reserved>=j.reserved
              AND a.ceiling>=a.reserved+a.settled+a.protected)=3"""),
        {"id": job_id, "run": run.id, "policy": p.id},
    ):
        raise Problem(403, "DENIED")
    return p


def finish(db, run, job_id, state, amount=None, call=None):
    # 撤权后仍要结清已发请求；不在此处授予查看或落地候选的权限。
    if state not in ("SETTLED", "PENDING", "RELEASED"):
        invalid()
    paid = billing.money(amount) if state == "SETTLED" else Decimal(0)
    args = {"id": job_id, "run": run.id, "state": state, "amount": paid}
    with db.begin_nested():
        job = db.execute(
            text("""SELECT * FROM semantic_job WHERE id=:id
                          AND run_id=:run FOR UPDATE"""),
            args,
        ).one()
        if job.state == state and job.settled == paid:
            return
        if job.state != "RESERVED" or paid > job.reserved:
            raise Problem(409, "STATE_CONFLICT")

        def adjust(kind, value):
            billing.adjust(
                db,
                run,
                f"semantic:{job_id}:{kind}",
                kind,
                value,
                call,
                reservation=job.reservation_key,
            )

        if state == "PENDING":
            adjust("pending", job.reserved)
        else:
            if paid:
                adjust("settle", paid)
            if paid < job.reserved:
                adjust("release", job.reserved - paid)
        db.execute(
            text("""UPDATE semantic_job SET state=:state,settled=:amount
                           WHERE id=:id"""),
            args,
        )
