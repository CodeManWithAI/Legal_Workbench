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
    extension = json.loads(
        (ROOT / "contracts/api/management.json").read_text(encoding="utf8")
    )
    legacy = set(login) | {"GET /cases", "GET /cases/{case_id}"} | set(extension)
    additions = json.loads(
        (ROOT / "contracts/api/intake.json").read_text(encoding="utf8")
    )
    organization = json.loads(
        (ROOT / "contracts/api/organization.json").read_text(encoding="utf8")
    )
    tasks = json.loads((ROOT / "contracts/api/ai.json").read_text(encoding="utf8"))
    parsing = json.loads(
        (ROOT / "contracts/api/parsing.json").read_text(encoding="utf8")
    )
    legal = json.loads((ROOT / "contracts/api/legal.json").read_text(encoding="utf8"))
    assert len(legal) == 8 and all(v["status"] == 200 for v in legal.values())
    assert {"GET /rule-packs", "POST /rule-packs"} <= set(extension)
    assert len(legacy) == 24 and routes == legacy | set(legal) | set(additions) | set(
        organization
    ) | set(tasks) | set(parsing)
    assert len(tasks) == 6 and "POST /cases/{case_id}/ai-runs" not in routes
    assert {path for path in tasks if path.startswith("POST ")} == {
        "POST /cases/{case_id}/ai-runs/{run_id}/" + action
        for action in ("cancel", "resume")
    }
    assert {k for k, v in organization.items() if v["status"] == 202} == {
        "POST /cases/{case_id}/organization/arguments/runs" + suffix
        for suffix in ("", "/{id}/control")
    }
    assert all(v["status"] in (200, 201, 202) for v in organization.values())
    assert all(example["status"] in (200, 201) for example in extension.values())
    assert cases["GET /cases"]["data"] == {"items": [], "next_cursor": None, "total": 0}
    for status in ["404", "503"]:
        assert set(cases[status]["error"]) == {"code", "message", "retryable"}


def test_response_versions():
    from uuid import uuid4

    from caseaxis.protocol import result

    rid = uuid4()
    assert json.loads(result(rid, {"revision": 1}, 201).body)["data"]["revision"] == 1
    for status, reason, code in [
        (409, None, "DEVICE_LIMIT"),
        (409, "KEY_CONFLICT", "KEY_CONFLICT"),
        (409, "STATE_CONFLICT", "STATE_CONFLICT"),
        (412, None, "STALE_REVISION"),
    ]:
        assert (
            json.loads(result(rid, None, status, reason).body)["error"]["code"] == code
        )


def test_acceptance():
    from uuid import uuid4

    from caseaxis.protocol import result

    assert (
        json.loads(result(uuid4(), {"state": "submitted"}, 202).body)["data"]["state"]
        == "submitted"
    )
    for code, status in [
        ("QUOTA_EXCEEDED", 422),
        ("HASH_MISMATCH", 422),
        ("PART_CONFLICT", 409),
        ("UPLOAD_REVOKED", 403),
    ]:
        assert (
            json.loads(result(uuid4(), None, status, code).body)["error"]["code"]
            == code
        )
