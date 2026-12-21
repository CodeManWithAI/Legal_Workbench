"""只接收刚完成解析的事件。预算先提交，外部处理期间不占用案件事务。"""

import logging
from time import monotonic

from psycopg.types.json import Jsonb
from sqlalchemy import text

from . import ai_billing, semantic_input
from . import semantic_budget as budget
from . import semantic_policy as policy
from .protocol import Problem

enabled = budget.enabled

# 只认本网关在调用供应商之前明确拒绝的原因。超时、用量缺失等仍须对账。
BEFORE_SEND = frozenset(
    {
        "BAD_SCOPE",
        "PRIVATE",
        "LOCAL_ONLY",
        "STALE_PRICE",
        "BUDGET",
        "CONFIG",
        "INVALID_INPUT",
        "INPUT_LIMIT",
        "ENDPOINT_FORBIDDEN",
    }
)


def charge(reply, upper):
    if not isinstance(reply, dict) or reply.get("tariff") not in ("off", "peak"):
        return None
    try:
        usage = {k: reply["usage"][k] for k in ("input_tokens", "output_tokens", "cached_tokens")}
        if any(type(n) is not int or n < 0 for n in usage.values()):
            return None
        if usage["cached_tokens"] > usage["input_tokens"]:
            return None
        amount = ai_billing.money(reply["cost"])
        if amount <= upper:
            return amount, usage
    except (KeyError, TypeError, ValueError, ArithmeticError):
        pass
    return None


def checked(db, run, job, part):
    from . import semantic_view

    budget.check_job(db, run, job)
    view = semantic_view.load(db, run)
    if not view or not policy.matches(view, part):
        raise Problem(412)
    return view


def deliver(rt, run, part):
    from . import semantic_view

    lines = part["lines"]
    levels = ["L1"] * (len(lines) + 1)
    upper = policy.estimates(policy.packet(lines, levels, True))
    packet = policy.packet(lines, levels, True, upper)
    with rt.db.begin() as db:
        job = budget.reserve(db, run, part["digest"], upper)
        if not job:
            return False
    with rt.db.begin() as db:
        try:
            checked(db, run, job, part)
            if not enabled():
                raise Problem(403)
        except Problem:
            budget.finish(db, run, job, "RELEASED")
            return False
    start = monotonic()
    try:
        reply = semantic_input.gateway("workflow_semantics.py", packet, 75, allow_hybrid=True)
    except Exception:  # noqa: BLE001  子进程中断，无法确定是否产生费用，禁止重发
        reply = None
    elapsed = round((monotonic() - start) * 1000)
    measured = charge(reply, upper)
    with rt.db.begin() as db:
        if measured is None:
            refused = (
                isinstance(reply, dict)
                and set(reply) == {"refused"}
                and isinstance(reply["refused"], str)
                and reply["refused"] in BEFORE_SEND
            )
            budget.finish(db, run, job, "RELEASED" if refused else "PENDING")
            return False
        amount, usage = measured
        try:
            current = checked(db, run, job, part)
        except Problem:
            current = None
        budget.finish(db, run, job, "SETTLED", amount)
        db.execute(
            text("""UPDATE semantic_job SET usage=:metrics, elapsed_ms=:elapsed,
            model=:model, tariff=:tariff WHERE id=:job AND run_id=:run"""),
            {
                "metrics": Jsonb(usage),
                "elapsed": elapsed,
                "job": job,
                "run": run.id,
                "model": policy.MODEL if reply.get("model") == policy.MODEL else "unknown",
                "tariff": reply["tariff"],
            },
        )
        if not current or not enabled():
            return False
        try:
            with db.begin_nested():
                notes = policy.review_candidates(current, [part], [reply])
                if notes:
                    semantic_view.save(db, run, job, notes)
        except Exception:  # noqa: BLE001  隔离候选保存失败，避免回滚已核实的结算
            logging.getLogger("caseaxis").warning("候选未保存，费用已核对")
            return False
    return True


def completed(rt, lease):
    if not enabled():
        return
    try:
        from . import semantic_view

        with rt.db.begin() as db:
            if not budget.ready(db):
                return
            run = db.execute(
                text("""SELECT r.*,p.item_id,p.file_version_id,p.source_revision
                FROM work_attempt a JOIN work_unit w ON w.id=a.unit_id
                JOIN ai_run r ON r.id=w.run_id JOIN parse_input p ON p.run_id=r.id
                WHERE a.lease_id=:lease AND r.state='SUCCEEDED' AND r.active"""),
                {"lease": lease},
            ).one_or_none()
            if not run:
                return
            budget.approved(db, run)
            view = semantic_view.load(db, run)
        if view:
            for part in policy.prepare_context(view):
                if not enabled() or not deliver(rt, run, part):
                    break
    except Problem:
        return
    except Exception as exc:  # noqa: BLE001  可选语义分支不影响本地解析工作进程
        logging.getLogger("caseaxis").warning("语义辅助未完成 %s", type(exc).__name__)
