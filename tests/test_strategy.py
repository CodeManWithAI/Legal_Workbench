"""在隔离库用合成论证和两名主办验证同案版本。"""

from uuid import uuid4

import pytest

from database.migrate import migrate
from tests.test_argument_decisions import decide, perform
from tests.test_argument_standard import standard  # noqa: F401
from tests.test_arguments import db19, enable, ready  # noqa: F401
from tests.test_case_commands import data, info, new
from tests.test_case_team import post
from tests.test_legal_citations import LAW, save


@pytest.fixture(scope="module", autouse=True)
def schema(space, db19):  # noqa: F811
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v20_strategy")


@pytest.fixture(autouse=True)
def features(monkeypatch):
    monkeypatch.setenv("CASEAXIS_STRATEGIES", "1")


def decided(lead, case, runtime, monkeypatch, req=None):
    run, report = perform(lead, case, runtime, monkeypatch, req, scenario="clean")
    url = run + "/strategy"
    assert lead.client.get(url).status_code == 412
    post(lead, run + "/decisions", decide(report), report["revision"])
    assert info(lead, run)["strategy_available"]
    return url


def test_basis(accounts, runtime, monkeypatch):
    lead = accounts["lead"]
    case = new(lead)
    law = save(lead, case, LAW)
    url = decided(lead, case, runtime, monkeypatch, ready(lead, case, law))
    view = info(lead, url)
    assert view["risks"] == ["交付差额待核"] and view["sources"]
    assert lead.client.get(url.replace(case, new(lead))).status_code == 404
    assert (
        lead.client.get(
            url.rsplit("/", 2)[0] + "/" + str(uuid4()) + "/strategy"
        ).status_code
        == 404
    )
    with monkeypatch.context() as env:
        env.delenv("CASEAXIS_STRATEGIES")
        assert lead.client.get(url).status_code == 404
    save(lead, case, LAW | {"previous_id": law["id"], "version": "更新版本"})
    response = lead.client.get(url)
    assert response.status_code == 412 and view["scope"] not in response.text


def test_new_term_cannot_read(accounts, runtime, monkeypatch):
    lead, s = accounts["lead"], accounts["successor"]
    case = new(lead)
    url = decided(lead, case, runtime, monkeypatch)
    post(
        lead,
        case + "/handover",
        {"new_lead_id": data(s.session())["membership_id"], "reason": "模拟交接"},
        info(lead, case)["revision"],
        "handover",
    )
    for actor in (lead, s):
        r = actor.client.get(url)
        assert r.status_code in (403, 404) and "交付差额" not in r.text


def plan(view):
    client = {
        "name": "委托甲",
        "goal": "核清第三方付款",
        "limits": "一个月内",
        "preference": "先调解",
        "confirmed": True,
    }
    path = {
        "key": "main",
        "name": "主方案",
        "premise": "须核对付款指示",
        "support": ["L01"],
        "counter": [],
        "risks": "收款归属待核",
        "steps": "先核实付款人",
        "owner": "主办",
        "time": "十日",
        "cost": "500元",
        "estimate": "",
        "switch": "收款人不确认时转补证",
        "fallback": "保留争议",
        "missing": "",
        "conflicts": [],
    }
    return {"basis": view["basis"], "draft": {"clients": [client], "paths": [path]}}


def test_preview_and_decisions(accounts, runtime, monkeypatch, space):
    from concurrent.futures import ThreadPoolExecutor

    from caseaxis.organization import Workspace
    from caseaxis.protocol import Problem
    from sqlalchemy import text

    from tests.test_case_commands import headers
    from tests.test_reasoning import fail

    b = accounts["lead"]
    url = decided(b, new(b), runtime, monkeypatch)
    view = info(b, url)
    body = plan(view)
    preview = url + "/preview"
    versions = url + "/versions"
    decisions = url + "/decisions"
    p = body["draft"]["paths"][0]
    checks = post(b, preview, body, 1)["checks"]["main"]
    assert checks["cost"] == "未知" and not checks["blocked"]
    assert info(b, url) == view
    p["support"] = ["E99"]
    fail(b, preview, body, 422, 1)
    p.update(support=["L01"], missing="付款指示", conflicts=["委托甲"])
    c = body["draft"]["clients"]
    c.append(c[0] | {"name": "委托乙", "limits": "立即结案", "confirmed": False})
    assert len(post(b, preview, body, 1)["checks"]["main"]["blocked"]) == 3
    full = body | {"reason": "比较费用与归属", "confirmed": True}
    fail(b, versions, full | {"basis": "旧版"}, 412, 1)
    key = uuid4()
    with monkeypatch.context() as env:
        record = Workspace.record

        def stop(self, result=None, error=None):
            if self.action == "org_strategy_version" and not error:
                raise Problem(503)
            return record(self, result, error)

        env.setattr(Workspace, "record", stop)
        fail(b, versions, full, 503, 1, key)
    assert info(b, url) == view
    saved = post(b, versions, full, 1, key=key, expected=201)
    assert post(b, versions, full, 1, key=key, expected=201) == saved
    fail(b, versions, full | {"reason": "换理由"}, 409, 1, key)
    decision = {
        "basis": view["basis"],
        "version_id": saved["version_id"],
        "reason": "核对客户要求",
    }
    fail(b, decisions, decision | {"action": "select", "path": "main"}, 409, 2)
    post(b, decisions, decision | {"action": "defer"}, 2)
    post(b, decisions, decision | {"action": "return"}, 3)
    p.update(missing="", conflicts=[], estimate="按报价")
    c[1]["confirmed"] = True

    def submit(_):
        return b.client.post(versions, headers=headers(b, 4), json=full).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, range(2))) == [201, 412]
    latest = info(b, url)
    assert latest["revision"] == 5 and len(latest["versions"]) == 2
    decision.update(action="select", path="main")
    fail(b, decisions, decision, 412, 5)
    decision.update(version_id=latest["versions"][0]["id"])
    post(b, decisions, decision, 5)
    assert [e["action"] for e in info(b, url)["events"]] == [
        "select",
        "modify",
        "return",
        "defer",
        "create",
    ]
    with space[1].connect() as db:
        logs = db.execute(
            text(
                "SELECT details,result_ref FROM case_audit WHERE action LIKE 'org_strategy_%'"
            )
        ).all()
        assert logs and "委托甲" not in str(logs) and "核对客户要求" not in str(logs)
        assert (
            db.scalar(
                text("SELECT count(*) FROM strategy_reference WHERE version_id=:v"),
                {"v": decision["version_id"]},
            )
            == 1
        )


def test_reassess(kit, runtime, monkeypatch):
    from tests.test_reasoning import fail

    b, _, case, _, _, items = kit
    request = ready(b, case)
    url = decided(b, case, runtime, monkeypatch, request)
    draft = plan(info(b, url))
    p = draft["draft"]["paths"][0]
    draft["draft"]["paths"].append(
        p | {"name": "备选", "key": "other", "support": ["M01"]}
    )
    full = draft | {"reason": "对照付款指示与收款确认", "confirmed": True}
    saved = post(b, url + "/versions", full, 1, expected=201)
    action = {
        "basis": full["basis"],
        "version_id": saved["version_id"],
        "path": "main",
        "action": "select",
        "reason": "原定方案",
    }
    post(b, url + "/decisions", action, 2)
    flag = action | {
        "action": "flag",
        "item_id": items[0],
        "reason": "关联第三方收款确认",
    }
    fail(b, url + "/decisions", flag | {"item_id": str(uuid4())}, 404, 3)
    post(b, url + "/decisions", flag, 3)
    assert info(b, url)["versions"][0]["affected"] == ["main"]
    fail(b, url + "/decisions", action, 409, 4)
    fail(b, url + "/versions", full, 409, 4)
    post(b, url + "/decisions", action | {"path": "other"}, 4)
    fresh = decided(
        b, case, runtime, monkeypatch, request | {"parent_run_id": url.split("/")[-2]}
    )
    assert b.client.get(url).status_code == 412
    updated = info(b, fresh)
    assert not updated["versions"][0]["current"]
    fail(
        b,
        fresh + "/versions",
        full | {"basis": updated["basis"], "confirmed": False},
        422,
        5,
    )
    second = post(
        b, fresh + "/versions", full | {"basis": updated["basis"]}, 5, expected=201
    )
    post(
        b,
        fresh + "/decisions",
        action | {"basis": updated["basis"], "version_id": second["version_id"]},
        6,
    )
    result = info(b, fresh)
    assert [e["action"] for e in result["events"]][:2] == ["select", "reassess"]
    assert result["versions"][0]["affected"] == [] and result["versions"][1][
        "affected"
    ] == ["main"]
