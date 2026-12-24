"""策略入口按当前库、论证能力和主办任期逐次核验。"""

import os
from dataclasses import dataclass

from sqlalchemy import text

from . import argument_pipeline, argument_scope, arguments
from .operations import digest
from .protocol import Problem


def enabled(db):
    return (
        os.getenv("CASEAXIS_STRATEGIES") == "1"
        and argument_scope.enabled(db)
        and db.scalar(
            text("""
            SELECT to_regclass('public.strategy_comparison') IS NOT NULL
               AND to_regclass('public.strategy_version') IS NOT NULL
               AND to_regclass('public.strategy_reference') IS NOT NULL
               AND to_regclass('public.strategy_decision') IS NOT NULL
        """)
        )
    )


@dataclass
class Basis:
    run: object
    plan: object
    decision: object
    subject: str
    signature: str
    comparison: object


def authorize(op):
    """包括重放在内的每一次请求，都重新核验主办、原件、独审及最终决定。"""
    if not enabled(op.db):
        raise Problem(404)
    argument_scope.authorize(op)
    run = arguments.run(op)
    if run.mode not in ("standard", "limited") or run.state not in ("APPROVED", "RESERVED"):
        raise Problem(412)
    plan = argument_scope.load_plan(op, run.plan_id)
    if not argument_scope.valid(op, plan):
        raise Problem(412)
    report = argument_pipeline.view(op, run)
    decision = op.query(
        """SELECT * FROM argument_decision WHERE run_id=:target
        AND actor_id=:viewer AND case_id=:cid AND firm_id=:firm
        AND review_set=:review AND content_digest=:content""",
        review=report["review_set"],
        content=report["content_digest"],
    ).first()
    if (
        not report["review_current"]
        or not decision
        or decision.choice != ("approve" if run.state == "APPROVED" else "reserve")
    ):
        raise Problem(412)
    subject = digest([plan.scope[k] for k in ("claim", "issue", "side", "opponent")])
    # 同一立场后续已有正式决定时，不能再拿旧链接覆盖新决定。
    newer = op.query(
        """SELECT s.payload FROM argument_run r
        JOIN argument_snapshot s ON r.snapshot_id=s.id
        JOIN argument_decision d ON d.run_id=r.id
        WHERE r.firm_id=:firm AND r.case_id=:cid AND r.owner_id=:viewer
        AND r.issue_key=:issue AND r.purpose='ARGUMENT' AND r.state IN ('RESERVED','APPROVED')
        AND d.created_at>:at""",
        issue=run.issue_key,
        at=decision.created_at,
    )
    if any(
        digest([s[k] for k in ("claim", "issue", "side", "opponent")]) == subject
        for s in newer.scalars()
    ):
        raise Problem(412)
    comparison = op.query(
        """SELECT id FROM strategy_comparison
        WHERE firm_id=:firm AND case_id=:cid AND owner_id=:viewer
        AND issue_key=:issue AND subject_digest=:subject""",
        issue=run.issue_key,
        subject=subject,
    ).scalar_one_or_none()
    signature = digest([str(run.id), str(decision.id), plan.fingerprint, report["content_digest"]])
    op.strategy = Basis(run, plan, decision, subject, signature, comparison)
