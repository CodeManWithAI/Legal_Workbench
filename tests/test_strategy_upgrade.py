"""策略工作台只升级日常分支，保持已审查的历史和原业务权限。"""

from contextlib import contextmanager

import pytest
from caseaxis import strategy_scope
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from database.migrate import migrate
from scripts.diagnose import check_postgres
from tests.conftest import isolated_space
from tests.test_ai_continuity import downgrade, summary, tables
from tests.test_argument_decisions import decide, perform
from tests.test_argument_standard import standard  # noqa: F401
from tests.test_arguments import db19, enable  # noqa: F401
from tests.test_case_commands import info, new
from tests.test_case_team import post

V20 = "v20_strategy"
V19 = "v19_argument_review"
NEW = {
    "strategy_comparison",
    "strategy_version",
    "strategy_reference",
    "strategy_decision",
}


def test_upgrade_keeps_decided_argument(accounts, space, runtime, monkeypatch):
    name, admin = space
    assert name.startswith("caseaxis_test_")
    lead = accounts["lead"]
    case = new(lead)
    path, report = perform(lead, case, runtime, monkeypatch, scenario="clean")
    post(lead, path + "/decisions", decide(report), report["revision"])
    original = info(lead, path)
    assert original["state"] == "RESERVED" and original["review_current"]
    endpoint = "/api/v1/case-options"
    monkeypatch.setenv("CASEAXIS_STRATEGIES", "1")
    assert not info(lead, endpoint).get("strategy_comparison")
    assert lead.client.get(path + "/strategy").status_code == 404
    check_postgres(runtime)
    old = tables(admin, V19)
    baseline = summary(admin, old)
    for _ in range(2):
        migrate(name, V20)
        check_postgres(runtime)
        assert tables(admin, V20) - old == NEW
        assert summary(admin, old) == baseline
        assert not any(n for n, _ in summary(admin, NEW).values())
    with runtime.db.connect() as db:
        for table in NEW:
            assert db.scalar(
                text("""SELECT has_table_privilege(:t,'INSERT')
                    AND has_table_privilege(:t,'SELECT')
                    AND NOT has_any_column_privilege(:t,'UPDATE')
                    AND NOT has_table_privilege(:t,'DELETE')"""),
                {"t": table},
            )
    current = info(lead, path)
    for key in (
        "id",
        "state",
        "revision",
        "review_set",
        "content_digest",
        "decision",
        "checks",
    ):
        assert current[key] == original[key]
    assert info(lead, endpoint)["strategy_comparison"]
    assert not info(accounts["assistant"], endpoint).get("strategy_comparison")
    for flag in ("CASEAXIS_ARGUMENTS", "CASEAXIS_STRATEGIES"):
        with monkeypatch.context() as env:
            env.delenv(flag)
            assert not info(lead, endpoint).get("strategy_comparison")
    downgrade(admin, V19)
    assert tables(admin, V19) == old
    assert not info(lead, endpoint).get("strategy_comparison")
    assert info(lead, path)["decision"] == original["decision"]


def test_incompatible_lab():
    with contextmanager(isolated_space)() as (name, admin):
        migrate(name, "v15_agents")
        with pytest.raises(DBAPIError, match="演练库"):
            migrate(name, V20)
        with admin.connect() as db:
            assert not strategy_scope.enabled(db)
        assert NEW.isdisjoint(tables(admin, "v15_agents"))
