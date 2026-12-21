"""合成回执测试，只验证本地组装和回查，不向模型发送数据。"""

from copy import deepcopy

import pytest
from caseaxis import semantic_input as source
from caseaxis import semantic_policy as policy

from tests.test_workflow_input import _view


def _reply(*kinds):
    return {
        "model": policy.MODEL,
        "prompt": policy.PROMPT,
        "items": [
            dict(id=i, type=kind, amounts=[], **dict.fromkeys(policy.FIELDS, ""))
            for i, kind in enumerate(kinds, 1)
        ],
    }


def test_local_context_and_version_checks(monkeypatch):
    view = _view("周然说我付了500元。", "我没有收到。")
    view["units"][0]["quality"]["sender"] = "周然"
    view.update(id="run", file_version_id="v1")
    original = deepcopy(view)

    def nearby(lines):
        assert lines == ["〔主体1〕说我付了500元。", "我没有收到。"]
        return {0: 1, 1: 0}, "bge-m3/test"

    monkeypatch.setattr(source, "related", nearby)
    plans = policy.prepare_context(view)
    replies = [_reply("转述", "否认收款")]
    replies[0]["items"][0].update(
        subject="〔主体1〕", amount="500元", amounts=["500元"], action="付了"
    )
    a, b = policy.review_candidates(view, plans, replies)
    assert a["subject"] == "〔主体1〕" and a["amounts"] == ["500元"]
    assert a["related_ids"] == b["ids"] == b["versions"] == ["2"]
    assert a["summary"]["category"] == "书证" and a["question"] and "不同" in a["hint"]
    assert "周然" not in str(a)
    assert view == original
    for key in ("id", "file_version_id", "source_revision"):
        assert not policy.review_candidates({**view, key: "another"}, plans, replies)
    for field, value in (("positions", {1: ["2"]}), ("lines", ["另一句"])):
        changed = dict(plans[0], **{field: value})
        assert not policy.review_candidates(view, [changed], replies)
    view["units"][1]["quality"]["sensitivity"] = "L2"
    assert not policy.review_candidates(view, plans, replies)


def test_frozen_semantics_no_writes(monkeypatch):
    monkeypatch.syspath_prepend(str(source.GATEWAY))
    from gateway.workflow_samples import SAMPLES

    monkeypatch.setattr(source, "related", lambda lines: ({}, None))
    for text, kind in SAMPLES:
        view = _view(text)
        plans = policy.prepare_context(view)
        notes = policy.review_candidates(view, plans, [_reply(kind)])
        assert [n["kind"] for n in notes] == [kind]
        assert notes[0]["summary"]["excerpt"] == text
        assert not policy.review_candidates(view, plans, [_reply()])
        if kind != "已付陈述":
            assert not policy.review_candidates(view, plans, [_reply("已付陈述")])


@pytest.mark.parametrize("reason", ["blocked", "changed", "private"])
def test_no_reuse_after_authorization_change(monkeypatch, reason):
    monkeypatch.setattr(source, "related", lambda lines: ({}, None))
    view = _view("我还没给你。")
    plans = policy.prepare_context(view)
    assert plans
    if reason == "blocked":
        view["passages"][0]["parts"][0]["blocked"] = True
    elif reason == "changed":
        view["units"][0]["review"]["revision"] = 999
    else:
        view["units"][0]["quality"]["hidden"] = True
    assert not policy.review_candidates(view, plans, [_reply("未付陈述")])


def test_semantic_view_roundtrip(accounts, runtime, space, monkeypatch, request):
    from decimal import Decimal

    from caseaxis import parse_jobs, semantic_budget, semantic_view
    from sqlalchemy import text

    from database.migrate import migrate
    from tests import test_parsing as parsing
    from tests.test_intake_flow import data, group, headers, info, manifest
    from tests.test_parsing_impacts import accept_text

    if not request.config.getoption("--live"):
        pytest.skip("需本机解析器和临时数据库")
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v12_semantic")
    team = group(accounts)
    lead, _, case, _ = team
    monkeypatch.delenv("CASEAXIS_EVIDENCE_CLOUD", raising=False)
    monkeypatch.setattr(parsing, "group", lambda _: team)

    def low(*args):
        body = manifest(*args)
        body["items"][0]["sensitivity"] = "L1"
        return body

    monkeypatch.setattr(parsing, "manifest", low)
    body = {"enabled": True, "case_limit": "10", "item_limit": "1"}
    data(
        lead.client.put(case + "/semantic-policy", headers=headers(lead, 0), json=body)
    )
    _, _, root, batch, _ = parsing.receive(
        accounts, runtime, monkeypatch, [("核对.txt", "我还没给你。".encode())]
    )
    rid = parsing.start(lead, root, batch)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    url = root + "/runs/" + rid
    with runtime.db.begin() as db:
        run = db.execute(
            text("""SELECT r.*,p.item_id,p.source_revision,p.file_version_id
            FROM ai_run r JOIN parse_input p ON p.run_id=r.id WHERE r.id=:r"""),
            {"r": rid},
        ).one()
        view = semantic_view.load(db, run)
        plans = policy.prepare_context(view)
        assert len(plans) == 1 and policy.matches(view, plans[0])
        notes = policy.review_candidates(view, plans, [_reply("未付陈述")])
        for account in semantic_budget.billing.accounts(db, run):
            db.execute(
                text("UPDATE budget_account SET ceiling=10 WHERE id=:id"),
                {"id": account.id},
            )
        job = semantic_budget.reserve(db, run, plans[0]["digest"], Decimal("0.1"))
        assert not semantic_view.save(db, run, job, notes)
        semantic_budget.finish(db, run, job, "SETTLED", Decimal("0.01"))
        db.execute(
            text("UPDATE semantic_job SET model=:m WHERE id=:j"),
            {"m": policy.MODEL, "j": job},
        )
        assert semantic_view.save(db, run, job, notes) == 1
        assert not semantic_view.save(db, run, job, notes)
    result = info(lead, url)
    assert result["semantic_notes"] == notes
    accept_text(lead, root, result["units"][0])
    assert not info(lead, url)["semantic_notes"]
    with runtime.db.begin() as db:
        assert semantic_view.load(db, run) is None
