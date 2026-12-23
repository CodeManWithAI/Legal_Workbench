"""AR05～07。隔离库、合成案件、合成模型回执。主办以独立会话提交决定。"""

from uuid import uuid4

from caseaxis.organization import Workspace
from caseaxis.protocol import Problem
from sqlalchemy import text

from tests.test_argument_standard import execute, standard  # noqa: F401
from tests.test_arguments import db19, enable, ready  # noqa: F401
from tests.test_case_commands import info, new
from tests.test_case_team import add, post
from tests.test_legal_citations import LAW, save
from tests.test_org_access import grant
from tests.test_org_facts import fact_input, prepare_evidence, propose
from tests.test_reasoning import draft, fail


def perform(b, c, runtime, monkeypatch, req=None, scenario="normal"):
    path = c + "/organization/arguments"
    report, _ = execute(b, runtime, monkeypatch, path, req or ready(b, c), scenario)
    assert report["can_decide"] and report["can_revise"]
    return path + "/runs/" + report["id"], report


def action(report, kind):
    t = next(x for x in report["targets"] if x["kind"] == kind)
    return {
        "action_key": str(uuid4()),
        "kind": kind,
        "target_id": t["target_id"],
        "target_revision": t["target_revision"],
        "reason": "仅供主办的复核意见",
    }


def decide(report, choice="reserve"):
    return {
        "review_set": report["review_set"],
        "content_digest": report["content_digest"],
        "choice": choice,
        "scope": "仅限已核记载，待核流水另查",
        "reason": "逐条核对现有依据",
        "residual_risks": ["交付差额待核"] if choice == "reserve" else [],
        "strategy_effect": "暂缓调整，补证后重新评估",
    }


def test_transfer_and_reserve(accounts, runtime, monkeypatch, space):
    b, a = accounts["lead"], accounts["assistant"]
    case = new(b)
    member = add(b, case, "assistant", a)
    path, report = perform(b, case, runtime, monkeypatch)
    rev = report["revision"]
    uri = path + "/issues/" + report["issues"][0]["id"]
    assert not report["can_approve"] and not report["can_reserve"]
    fail(b, path + "/decisions", decide(report), 409, rev)
    assert a.client.get(path).status_code in (403, 404)
    payload = action(report, "supplement") | {
        "matrix_version": report["matrix_version"],
        "title": "补交收款回单",
        "owner_id": member,
    }
    fail(b, uri + "/actions", payload, 403, rev)
    grant(b, case, member, "upload")
    report = info(b, path)
    payload["matrix_version"] = report["matrix_version"]
    fail(b, uri + "/actions", payload | {"target_revision": 99}, 412, rev)
    fail(b, uri + "/actions", payload | {"target_id": str(uuid4())}, 404, rev)
    key = uuid4()
    with monkeypatch.context() as env:
        record = Workspace.record

        def deny_success(self, result=None, error=None):
            if self.action == "org_argument_action" and not error:
                raise Problem(503)
            return record(self, result, error)

        env.setattr(Workspace, "record", deny_success)
        fail(b, uri + "/actions", payload, 503, rev, key)
    assert not info(b, path)["transfers"]
    assert not info(a, case + "/intake-options")["tasks"]
    assert info(b, case + "/organization/reasoning")["rows"][0]["revision"] == 2
    receipt = post(b, uri + "/actions", payload, rev, key=key, expected=201)
    assert post(b, uri + "/actions", payload, rev, key=key, expected=201) == receipt
    fail(b, uri + "/actions", payload, 409, rev + 1)
    tasks = info(a, case + "/intake-options")["tasks"]
    assert len(tasks) == 1 and tasks[0]["id"] == receipt["task_id"]
    assert "主办" not in str(tasks) and tasks[0]["title"] == "补交收款回单"
    assert a.client.get(path).status_code in (403, 404)
    with space[1].begin() as db:
        db.execute(
            text("UPDATE case_task SET state='closed' WHERE id=:id"),
            {"id": receipt["task_id"]},
        )
    changed = info(b, path)
    assert changed["review_current"] and not changed["stale"]
    assert changed["transfers"][0]["task_state"] == "closed"
    assert changed["issues"][0]["state"] == "open" and not changed["can_reserve"]
    for kind in ("verify_law", "revise"):
        payload = action(changed, kind)
        post(b, uri + "/actions", payload, changed["revision"], expected=201)
        changed = info(b, path)
    assert len(changed["transfers"]) == 3
    assert len(info(a, case + "/intake-options")["tasks"]) == 1
    disposition = {
        "choice": "reserve",
        "prior_revision": 1,
        "scope": "收款凭证",
        "reason": "交易对应关系未核",
        "source_aliases": ["L01"],
        "action_id": receipt["action_id"],
    }
    fail(
        b,
        uri + "/dispositions",
        disposition | {"source_aliases": ["E99"]},
        422,
        changed["revision"],
    )
    post(b, uri + "/dispositions", disposition, changed["revision"])
    final = info(b, path)
    assert final["can_reserve"] and not final["can_approve"]
    fail(b, path + "/decisions", decide(final, "approve"), 409, final["revision"])
    fail(
        b,
        path + "/decisions",
        decide(final) | {"residual_risks": []},
        422,
        final["revision"],
    )
    fail(
        b,
        path + "/decisions",
        decide(final) | {"content_digest": "changed"},
        412,
        final["revision"],
    )
    saved = post(b, path + "/decisions", decide(final), final["revision"])
    assert saved["state"] == "RESERVED"
    assert info(b, path)["stop_reason"] is None
    report = info(b, path)
    assert (
        not report["can_decide"]
        and report["decision"]["strategy_effect"] == "暂缓调整，补证后重新评估"
    )
    with space[1].connect() as db:
        logs = db.execute(
            text("""SELECT details,result_ref FROM case_audit
          WHERE case_id=:c AND action IN ('org_argument_action','org_argument_decision')"""),
            {"c": case.split("/")[-1]},
        ).all()
        assert logs and "仅供主办" not in str(logs) and "暂缓调整" not in str(logs)


def test_revision_invalidates_review(accounts, runtime, monkeypatch):
    b = accounts["lead"]
    path, report = perform(b, new(b), runtime, monkeypatch)
    _, challenge, response = report["parts"]
    revision = report["revision"]
    body = {
        "text": "缩小主张，等待补证。",
        "prior_revision": 1,
        "reason": "补充条件",
        "source_aliases": ["L01"],
    }
    fail(b, path + "/parts/" + challenge["id"] + "/revisions", body, 404, revision)
    url = path + "/parts/" + response["id"] + "/revisions"
    fail(b, url, body | {"source_aliases": ["E99"]}, 422, revision)
    fail(b, url, body | {"prior_revision": 9}, 412, revision)
    post(b, url, body, revision, expected=201)
    current = info(b, path)
    assert current["history"] == [response] and not current["review_current"]
    assert current["parts"][-1]["author"] == "lawyer"
    assert current["state"] == "STALE" and not current["can_reserve"]
    fail(b, path + "/decisions", decide(report), 409, current["revision"])


def test_stale_law_denies_prior_approval(accounts, runtime, monkeypatch):
    b = accounts["lead"]
    case = new(b)
    law = save(b, case, LAW)
    path, report = perform(b, case, runtime, monkeypatch, ready(b, case, law), "clean")
    assert report["can_reserve"] and not report["can_approve"]
    save(b, case, LAW | {"version": "新版本", "previous_id": law["id"]})
    stale = info(b, path)
    assert stale["stale"] and not stale["parts"]
    fail(b, path + "/decisions", decide(report), 412, report["revision"])


def test_execution_gaps_block_reserve(accounts, runtime, monkeypatch, space):
    b = accounts["lead"]
    case = new(b)
    path, report = perform(b, case, runtime, monkeypatch, scenario="clean")
    assert report["can_reserve"]
    with space[1].begin() as db:
        db.execute(
            text("""UPDATE work_result SET uncovered='["L01"]'
            WHERE id=(SELECT accepted_result_id FROM argument_step
               WHERE run_id=:r AND phase='preread')"""),
            {"r": report["id"]},
        )
    assert not info(b, path)["can_reserve"]
    fail(b, path + "/decisions", decide(report), 409, report["revision"])
    assert (
        post(b, path + "/decisions", decide(report, "return"), report["revision"])[
            "state"
        ]
        == "STALE"
    )


def test_ledger_and_clean_review(kit, runtime, monkeypatch):
    b, _, case, root, _, _ = kit
    refs = prepare_evidence(kit)
    p = propose(b, root, refs[0], "还款陈述")
    prop = root + "/propositions/" + p["id"]
    f = fact_input([p["use"]])
    candidate = post(b, prop + "/facts", f, 1, expected=201)
    fact = post(
        b,
        root + "/facts/" + candidate["id"] + "/decisions",
        f | {"decision": "律师确认", "reason": "逐条对照", "scope": "仅指原话"},
        1,
    )
    matrix = root + "/reasoning"
    evidence = info(b, matrix)["facts"][0]
    law = save(b, case, LAW)
    extra = {"fact_ids": [fact["id"]], "support_ids": evidence["source_ids"]}
    req = ready(b, case, law, **extra)
    path, report = perform(b, case, runtime, monkeypatch, req)
    uri = path + "/issues/" + report["issues"][0]["id"]
    transfer = post(
        b,
        uri + "/actions",
        action(report, "verify_fact"),
        report["revision"],
        expected=201,
    )
    assert transfer["target_id"] == fact["id"] and not transfer["task_id"]
    post(b, path + "/decisions", decide(report, "return"), transfer["revision"])
    target = matrix + "/" + req["rows"][0]["id"]
    board = info(b, matrix)
    new_body = draft(board, citation_ids=[law["id"]], **extra)
    post(b, target + "/edit", new_body, 2)
    post(
        b,
        target + "/decision",
        {"version": board["version"], "decision": "confirm", "reason": "仅指原话"},
        3,
    )
    req["rows"][0]["revision"] = 4
    path, report = perform(b, case, runtime, monkeypatch, req, "clean")
    assert report["can_approve"] and not report["can_reserve"]
    issue = post(
        b,
        prop + "/issues",
        {
            "uses": [p["use"]],
            "issue_type": "陈述",
            "question": "有无进一步澄清",
            "risk": "重大",
        },
        1,
        expected=201,
    )
    for i, stage in enumerate(("核查中", "已有解释", "律师已处理"), 1):
        assert not info(b, path)["can_approve"]
        fail(b, path + "/decisions", decide(report, "approve"), 409, report["revision"])
        issue = post(
            b,
            root + "/issues/" + issue["id"] + "/decisions",
            {"decision": stage, "reason": "核查原件", "scope": "仅指原话"},
            i,
        )
    assert info(b, path)["can_approve"]
    final = post(b, path + "/decisions", decide(report, "approve"), report["revision"])
    assert final["state"] == "APPROVED" and not info(b, path)["can_approve"]
    save(b, case, LAW | {"version": "下一版本", "previous_id": law["id"]})
    invalid = info(b, path)
    assert invalid["stale"] and not invalid.get("decision")
