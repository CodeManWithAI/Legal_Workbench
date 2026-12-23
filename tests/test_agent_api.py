from uuid import uuid4

import pytest
from caseaxis import agent_flow, agent_graph, ai_dispatch
from sqlalchemy import text

from database.migrate import migrate
from tests.test_ai_dispatch import complete, route
from tests.test_case_commands import data, headers, info, new


@pytest.fixture(scope="module")
def agent_app(request, space):
    pytest.importorskip("langgraph.checkpoint.postgres")
    with pytest.MonkeyPatch.context() as env:
        env.setenv("CASEAXIS_AI_FIXTURES", "1")
        env.setenv("CASEAXIS_AGENT_LAB", "1")
        migrate(space[0], "v15_agents")
        agent_graph.initialize(space[0])
        yield request.getfixturevalue("accounts")


def test_authorization(agent_app, runtime):
    lead = agent_app["lead"]
    c = new(lead)
    endpoint = c + "/agent-runs"
    plan = info(lead, endpoint)
    assert not plan["history"]
    assert agent_app["assistant"].client.get(endpoint).status_code == 404

    def submit(body, key=None):
        return lead.client.post(endpoint, headers=headers(lead, key=key), json=body)

    assert submit({"signature": "old"}).status_code == 412
    assert (
        submit({"signature": plan["signature"], "file_id": str(uuid4())}).status_code
        == 400
    )
    key = uuid4()
    res = data(submit({"signature": plan["signature"]}, key), 202)
    assert data(submit({"signature": plan["signature"]}, key), 202) == res
    path = endpoint + "/" + res["run_id"]
    assert len(info(lead, path)["run"]["branches"]) == 6
    with runtime.db.begin() as db:
        route(db)
        for _ in range(6):
            complete(db, ai_dispatch.claim(db, 2))
        agent_flow.recover(db)
    row = info(lead, path)["run"]
    assert row["phase"] == "APPROVAL" and row["budget"]["used"] == 6
    b = {"choice": "approve", "summary": row["summary"]}
    assert (
        lead.client.post(
            path + "/decision", headers=headers(lead, 1), json=b
        ).status_code
        == 412
    )
    h = headers(lead, row["revision"])
    receipt = data(lead.client.post(path + "/decision", headers=h, json=b))
    assert data(lead.client.post(path + "/decision", headers=h, json=b)) == receipt
    with runtime.db.begin() as db:
        agent_flow.recover(db)
    item = info(lead, path)["run"]
    assert item["phase"] == "FOLLOWUP"
    stop = c + "/ai-runs/" + res["run_id"]
    cancelled = data(
        lead.client.post(
            stop + "/cancel", headers=headers(lead, item["revision"]), json={}
        )
    )
    assert cancelled["state"] == "CANCELLED"
    assert (
        lead.client.post(
            stop + "/resume", headers=headers(lead, cancelled["revision"]), json={}
        ).status_code
        == 409
    )
    with runtime.db.begin() as db:
        assert db.scalar(text("select count(*) from legal_request")) == 0
        assert (
            db.scalar(
                text("select count(*) from agent_flow where batch_id is not null")
            )
            == 1
        )
