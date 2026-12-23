"""同一隔离案贯穿日常升级、挖掘送核、要件判断、补证及后续更正。"""

from sqlalchemy import text

from database.migrate import migrate
from scripts.diagnose import check_postgres
from tests.test_case_commands import data, info
from tests.test_case_team import post
from tests.test_evidence_mining import advance, count_state, load, request, start
from tests.test_legal_citations import LAW, save
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_library import search
from tests.test_reasoning import draft


def test_daily_reasoning_path(kit, space, runtime):
    lead, assistant, case, base, _, _ = kit
    name, admin = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "v14_legal")
    source_ids = list(load(kit))
    entries = approve(lead, base, submit_draft(lead, base, [[s] for s in source_ids]))[
        "entries"
    ]
    parts = [
        info(lead, base + "/entries/" + entry)["record"]["parts"][0]
        for entry in entries
    ]
    by_unit = {part["unit_id"]: part["id"] for part in parts}
    law = save(lead, case, LAW)
    before = count_state(admin)
    for target in ("v16_mining", "v17_fact_link", "v18_reasoning"):
        migrate(name, target)
        check_postgres(runtime)
        assert count_state(admin) == before
    migrate(name)  # 桌面默认启动不得切换版本或分支。
    with admin.connect() as conn:
        assert (
            conn.scalar(text("SELECT version_num FROM alembic_version"))
            == "v18_reasoning"
        )
        assert conn.scalar(text("SELECT to_regclass('public.agent_flow')")) is None
    matrix = base + "/reasoning"
    mining = start(lead, base + "/mining")
    wait = advance(runtime, lead, mining, "WAITING")
    post(lead, mining + "/decision", {"choice": "skip"}, wait["revision"])
    run = info(lead, mining)["run"]
    branch = next(b for b in run["branches"] if b["skill"] == "C05")
    finding = branch["findings"][0]
    assert "42,000.00" in finding["text"]
    target = {"branch_id": branch["id"], "index": 0}
    review = post(
        lead,
        mining + "/review",
        target | {"decision": "采纳", "reason": "核对两份记载"},
        run["revision"],
    )
    assert count_state(admin) == before
    statement = "借条载明32万元，回单载明27.8万元"
    body = target | {
        "statement": statement,
        "event": "2026年11月12日",
        "sources": [
            {"ref": by_unit[r["id"]], "direction": "正向"} for r in finding["refs"]
        ],
    }
    prop = post(lead, mining + "/fact", body, review["revision"])
    candidate = info(lead, base + "/propositions/" + prop["id"])
    pending = next(r for r in candidate["relations"] if r["kind"] == "fact")
    assert not info(lead, matrix)["facts"]
    decision = {
        "decision": "律师确认",
        "statement": statement,
        "reason": "已逐项对照原件",
        "scope": "仅确认文书记载",
        "uses": pending["uses"],
        "verify_uses": True,
    }
    fact = post(lead, base + "/facts/" + pending["id"] + "/decisions", decision, 1)
    graph = data(request(lead, base + "/evidence-graph", {}))
    assert any(n["label"] == statement and n["kind"] == "fact" for n in graph["nodes"])
    records = {r["id"]: r for r in search(lead, base, view="workspace")["records"]}
    assert (
        records[prop["id"]]["event"] == body["event"] and records[fact["id"]]["premise"]
    )
    board = info(lead, matrix)
    assert board["facts"][0]["id"] == fact["id"]
    assert set(board["facts"][0]["source_ids"]) == set(source_ids[:2])
    row = post(
        lead,
        matrix,
        draft(
            board,
            issue="是否已足额交付",
            element="交付金额",
            fact_ids=[fact["id"]],
            support_ids=source_ids[:1],
            counter_ids=source_ids[1:2],
            citation_ids=[law["id"]],
            gap="4.2万元差额待核",
            advice="核查其他付款或代收凭证",
        ),
        None,
    )
    url = matrix + "/" + row["id"]
    post(
        lead,
        url + "/decision",
        {
            "version": board["version"],
            "decision": "confirm",
            "reason": "保留差额疑点，不推断交付结果",
        },
        row["revision"],
    )
    task = {
        "version": board["version"],
        "title": "补充其他交付凭证",
        "owner_id": info(assistant, case + "/intake-options")["viewer"],
    }
    post(lead, url + "/task", task, 2)
    assert (
        info(assistant, case + "/intake-options")["tasks"][0]["related_id"] == row["id"]
    )
    assert info(lead, matrix)["rows"][0]["state"] == "CONFIRMED"
    post(
        lead,
        base + "/entries/" + entries[0] + "/withdrawals",
        {"reason": "核对新版"},
        1,
    )
    changed = info(lead, matrix)
    assert not changed["facts"] and changed["rows"][0]["state"] == "STALE"
    assert request(lead, url + "/task", task, 3).status_code == 412
    after = count_state(admin)
    for table in ("budget_hold", "usage_entry", "legal_request", "legal_point_event"):
        assert after[table] == before[table]
