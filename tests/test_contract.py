import json
from datetime import datetime
from uuid import UUID

from caseaxis.runtime import ROOT


def test_auth_contract():
    samples = json.loads((ROOT / "contracts/api/auth.json").read_text(encoding="utf8"))
    fields = {
        "GET /auth/bootstrap": ("", "csrf_token"),
        "POST /auth/login": (
            "login_key password",
            "account_id membership_id role expires_at csrf_token",
        ),
        "GET /auth/session": (
            "",
            "account_id membership_id role expires_at csrf_token display_name firm_name firm_id",
        ),
        "POST /auth/logout": ("", "signed_out"),
    }
    assert samples.keys() == fields.keys()
    for endpoint, (request, response) in fields.items():
        entry = samples[endpoint]
        assert set(entry["body"] or {}) == set(request.split())
        obj = entry["response"]
        assert set(obj) == {"request_id", "data"} and UUID(obj["request_id"])
        assert set(obj["data"]) == set(response.split())
        for key, value in obj["data"].items():
            if key.endswith("_id"):
                UUID(value)
            if key.endswith("_at"):
                assert datetime.fromisoformat(value).tzinfo


def test_all_routes():
    from caseaxis.main import app

    cases = json.loads((ROOT / "contracts/api/cases.json").read_text(encoding="utf8"))
    login = json.loads((ROOT / "contracts/api/auth.json").read_text(encoding="utf8"))
    routes = {
        verb + " " + route.path.removeprefix("/api/v1")
        for route in app.routes
        for verb in route.methods
    }
    assert routes == set(login) | {"GET /cases", "GET /cases/{case_id}"} and len(routes) == 6
    assert cases["GET /cases"]["data"] == dict(items=[], next_cursor=None, total=0)
    for status in ["404", "503"]:
        assert set(cases[status]["error"]) == {"code", "message", "retryable"}
