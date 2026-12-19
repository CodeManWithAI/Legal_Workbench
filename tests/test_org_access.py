from datetime import UTC, datetime, timedelta

from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import add, post


def grant(b, c, member, act, scope="case", expected=201):
    payload = {
        "grantee_id": member,
        "action": act,
        "scope": scope,
        "valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
    }
    if expected != 201:
        from tests.test_case_team import proof

        h = headers(b, info(b, c)["revision"])
        h["X-Step-Up"] = data(proof(b, c, "grant", payload, h))["proof"]
        assert (
            b.client.post(c + "/grants", json=payload, headers=h).status_code
            == expected
        )
        return
    return post(
        b, c + "/grants", payload, info(b, c)["revision"], "grant", expected=expected
    )


def test_actions(accounts):
    b = accounts["lead"]
    c = new(b)
    a = add(b, c, "assistant", accounts["assistant"])
    l = add(b, c, "counsel", accounts["counsel"])
    grant(b, c, a, "organize")
    assert info(accounts["assistant"], c + "/intake-options")["actions"] == ["organize"]
    grant(b, c, a, "edit_split")
    for act in [
        "verify_material",
        "confirm_split",
        "verify_fact",
        "confirm_origin",
        "resolve_conflict",
    ]:
        grant(b, c, a, act, expected=400)
        grant(b, c, l, act)
    assert (
        "read_original"
        not in info(accounts["counsel"], c + "/intake-options")["actions"]
    )
