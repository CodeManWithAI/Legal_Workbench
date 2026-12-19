"""案件范围内的整理接口与操作权限。"""

from fastapi import Request

from . import ledger, library, origins
from .organization import serve
from .protocol import PREFIX

BASE = PREFIX + "/cases/{case_id}/organization/"
ROUTES = [
    ("POST", "search", None, library.browse, 200),
    ("GET", "items/{id}", None, library.item, 200),
    ("POST", "items/{id}/units", "edit_split", library.annotate, 201),
    ("GET", "units/{id}", None, library.unit, 200),
    ("POST", "items/{id}/reviews", None, library.review, 200),
    ("POST", "drafts", "edit_split", library.draft, 201),
    ("GET", "drafts/{id}", None, library.draft_info, 200),
    ("POST", "drafts/{id}/revisions", "edit_split", library.revise, 200),
    ("POST", "drafts/{id}/decisions", "confirm_split", library.decide, 200),
    ("GET", "entries/{id}", None, library.entry, 200),
    ("POST", "entries/{id}/withdrawals", "confirm_split", library.withdraw, 200),
    ("GET", "refs/{id}", None, library.locate, 200),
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
            return execute(
                request, serve, action, handler, request.path_params.get("id"), body, status
            )

        return get if method == "GET" else post

    for method, path, action, handler, status in ROUTES:
        app.add_api_route(
            BASE + path,
            endpoint(method, action, handler, status),
            methods=[method],
            name="org_" + handler.__name__,
        )
