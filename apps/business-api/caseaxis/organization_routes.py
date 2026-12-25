"""案件范围内的整理接口与操作权限。"""

from functools import wraps

from fastapi import Request
from fastapi.responses import StreamingResponse

from . import (
    argument_decisions,
    argument_practice,
    argument_scope,
    arguments,
    case_conflicts,
    evidence_graph,
    fact_generation,
    ledger,
    library,
    mining,
    origins,
    reasoning,
    retrieval,
    strategies,
)
from .batch_review import batch_review
from .conflict_progress import Scan
from .intake_access import Transfer
from .organization import serve
from .parse_routes import plan_stream
from .protocol import PREFIX, Problem

BASE = PREFIX + "/cases/{case_id}/organization/"
ROUTES = [
    ("POST", "arguments/runs/{id}/strategy/preview", None, strategies.strategy_preview, 200),
    ("POST", "arguments/runs/{id}/strategy/versions", None, strategies.strategy_version, 201),
    ("POST", "arguments/runs/{id}/strategy/decisions", None, strategies.strategy_decision, 200),
    ("GET", "arguments/runs/{id}/strategy", None, strategies.strategy_detail, 200),
    ("POST", "arguments/runs/{id}/practice", None, argument_practice.argument_practice, 201),
    ("POST", "arguments/runs/{id}/parts/{part_id}/revisions", None, argument_decisions.argument_revision, 201),
    ("POST", "arguments/runs/{id}/issues/{issue_id}/actions", None, argument_decisions.argument_action, 201),
    ("POST", "arguments/runs/{id}/issues/{issue_id}/dispositions", None, argument_decisions.argument_disposition, 200),
    ("POST", "arguments/runs/{id}/decisions", None, argument_decisions.argument_decision, 200),
    ("GET", "arguments/options", None, arguments.argument_options, 200),
    ("POST", "arguments/plans", None, argument_scope.argument_plan, 201),
    ("POST", "arguments/drafts", None, argument_scope.argument_draft, 201),
    ("GET", "arguments/runs", None, arguments.argument_history, 200),
    ("POST", "arguments/runs", None, arguments.argument_start, 202),
    ("GET", "arguments/runs/{id}", None, arguments.argument_detail, 200),
    ("POST", "arguments/runs/{id}/control", None, arguments.argument_control, 202),
    ("GET", "arguments/runs/{id}/sources/{alias}", None, arguments.argument_source, 200),
    ("GET", "reasoning", None, reasoning.reasoning_view, 200),
    ("POST", "reasoning", None, reasoning.reasoning_create, 200),
    ("POST", "reasoning/{id}/edit", None, reasoning.reasoning_edit, 200),
    ("POST", "reasoning/{id}/decision", None, reasoning.reasoning_decision, 200),
    ("POST", "reasoning/{id}/task", None, reasoning.reasoning_task, 200),
    ("GET", "mining", None, mining.mining_view, 200),
    ("GET", "mining/{id}", None, mining.mining_view, 200),
    ("POST", "mining/start", None, mining.mining_start, 200),
    ("POST", "mining/{id}/decision", None, mining.mining_decision, 200),
    ("POST", "mining/{id}/cancel", None, mining.mining_cancel, 200),
    ("POST", "mining/{id}/review", None, mining.mining_review, 200),
    ("POST", "mining/{id}/fact", "verify_fact", mining.mining_fact, 200),
    ("POST", "evidence-graph", None, evidence_graph.evidence_graph, 200),
    ("GET", "retrieval/status", None, retrieval.retrieval_status, 200),
    ("POST", "retrieval/build", None, retrieval.build_index, 200),
    ("POST", "retrieval/search", None, retrieval.retrieve, 200),
    ("POST", "retrieval/review", None, retrieval.review_leads, 200),
    ("GET", "retrieval/packs/{id}", None, retrieval.retrieval_pack, 200),
    ("GET", "retrieval/source/{id}", None, retrieval.retrieval_source, 200),
    ("GET", "retrieval/review-source/{id}", None, retrieval.review_source, 200),
    ("POST", "search", None, library.browse, 200),
    ("GET", "items/{id}", None, library.item, 200),
    ("POST", "items/{id}/units", "edit_split", library.annotate, 201),
    ("GET", "units/{id}", None, library.unit, 200),
    ("POST", "items/{id}/batch-reviews", "verify_material", batch_review, 200),
    ("POST", "items/{id}/reviews", None, library.review, 200),
    ("POST", "drafts/confirm", "confirm_split", library.confirm_draft, 200),
    ("POST", "drafts", "edit_split", library.draft, 201),
    ("GET", "drafts/{id}", None, library.draft_info, 200),
    ("POST", "drafts/{id}/revisions", "edit_split", library.revise, 200),
    ("POST", "drafts/{id}/decisions", "confirm_split", library.decide, 200),
    ("GET", "entries/{id}", None, library.entry, 200),
    ("POST", "entries/{id}/withdrawals", "confirm_split", library.withdraw, 200),
    ("GET", "refs/{id}", None, library.locate, 200),
    ("POST", "facts/generate", "verify_fact", fact_generation.generate_facts, 200),
    ("POST", "facts/manual", "verify_fact", fact_generation.manual_fact, 201),
    ("POST", "facts/confirm-all", "verify_fact", ledger.confirm_facts, 200),
    ("POST", "facts/check-conflicts", "resolve_conflict", case_conflicts.check_case_conflicts, 200),
    ("POST", "facts/conflict-status", "resolve_conflict", case_conflicts.conflict_status, 200),
    ("POST", "facts/conflict-decisions", "resolve_conflict", case_conflicts.decide_case_conflict, 200),
    ("POST", "propositions", "edit_split", ledger.propose, 201),
    ("GET", "propositions/{id}", None, ledger.proposition, 200),
    ("POST", "propositions/{id}/uses", None, ledger.use, 200),
    ("POST", "propositions/{id}/facts", None, ledger.candidate, 201),
    ("GET", "facts/{id}", None, ledger.fact, 200),
    ("POST", "facts/{id}/assessments", "verify_fact", ledger.assess, 200),
    ("POST", "facts/{id}/decisions", "verify_fact", ledger.verify, 200),
    ("POST", "propositions/{id}/origins", "edit_split", origins.origin, 201),
    ("GET", "origins/{id}", None, origins.group, 200),
    ("POST", "origins/{id}/decisions", "confirm_origin", origins.judge, 200),
    ("POST", "propositions/{id}/check-conflicts", None, origins.check_conflicts, 200),
    ("POST", "propositions/{id}/issues", "edit_split", origins.issue, 201),
    ("GET", "issues/{id}", None, origins.problem, 200),
    ("POST", "issues/{id}/decisions", "resolve_conflict", origins.resolve, 200),
]


def register(app, execute):
    def endpoint(method, action, handler, status):
        def get(request: Request):
            return execute(
                request, serve, action, handler, request.path_params.get("id"), {}, status
            )

        def post(request: Request, body: dict):
            target = request.path_params.get("id")
            result = execute(request, serve, action, handler, target, body, status)
            if not isinstance(result, Transfer):
                return result
            if isinstance(result, Scan):
                return result.response(lambda: complete(request, target, body, result))
            if handler is case_conflicts.check_case_conflicts and request.headers.get("accept") == "application/x-ndjson":
                return StreamingResponse(
                    plan_stream(request, lambda: complete(request, target, body, result)),
                    media_type="application/x-ndjson",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
                )
            return complete(request, target, body, result)

        def complete(request, target, body, result):
            try:
                analysis = result.perform()
            except Exception:  # noqa: BLE001 离线推理失败不得泄露原文
                analysis = Problem(503)

            @wraps(handler)
            def finish(op, key, payload):
                return handler(op, key, payload, analysis=analysis)

            return execute(request, serve, action, finish, target, body, status)

        return get if method == "GET" else post

    for method, path, action, handler, status in ROUTES:
        app.add_api_route(
            BASE + path,
            endpoint(method, action, handler, status),
            methods=[method],
            name="org_" + handler.__name__,
        )
