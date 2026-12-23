"""V0.8-2 / 3。独立库，按冻结的五个阶段注入合成回执，不调用模型。"""

from types import SimpleNamespace

import pytest
from caseaxis import argument_pipeline as pipe
from caseaxis import argument_roles as roles
from caseaxis import argument_scope
from caseaxis.mining_worker import owner_workspace
from caseaxis.operations import digest
from psycopg.types.json import Jsonb
from sqlalchemy import text

from tests.test_argument_amounts import result
from tests.test_argument_roles import ref
from tests.test_argument_worker import job  # noqa: F401
from tests.test_arguments import db19, enable  # noqa: F401


def challenge(key="A01", **changes):
    return {
        "kind": "challenge",
        "key": key,
        "text": "如何核对本笔交付？",
        "target": "P01",
        "origin": "simulated",
        "risk": "normal",
        "impact": "本笔交付",
        "gap": "交易对象待核",
        "refs": [],
    } | changes


def test_risk_priority():
    old = challenge(refs=[{"alias": "E01"}])
    new = challenge(
        "A02", text="交易对应证据在哪里？", risk="major", refs=[{"alias": "E02"}]
    )
    different = challenge("A03", gap="性质待核")
    other = challenge("A04", target="P02")
    another = challenge("A05", text="第二笔交付如何核对？")
    result = pipe.deduplicate([old, different, new, other, another])
    assert [r["key"] for r in result] == ["A01", "A03", "A04", "A05"]
    assert result[0]["risk"] == "major" and result[0]["text"] == new["text"]
    assert {r["alias"] for r in result[0]["refs"]} == {"E01", "E02"}
    assert pipe.deduplicate(result) == result
    assert (
        len(
            pipe.deduplicate(
                [
                    challenge(gap="差额7万元待核"),
                    challenge("A02", gap="相差70000元待查"),
                    challenge("A03", gap="7万元款项性质待核"),
                    challenge("A04", gap="差额7.1万元待核"),
                ]
            )
        )
        == 3
    )


def step(op, run, phase):
    """仅构造步骤元数据，不依赖生产派发顺序，避免让步骤之间共享上下文。"""
    existing = op.query(
        "SELECT id,work_unit_id FROM argument_step WHERE run_id=:r AND phase=:phase",
        r=run.id,
        phase=phase,
    ).first()
    if existing:
        sid, unit = existing
    else:
        unit = op.query(
            """INSERT INTO work_unit(run_id,pool,shard,stage,priority,mandatory,state)
               VALUES(:r,'argument:local',:n,:stage,1,true,'RUNNING') RETURNING id""",
            r=run.ai_run_id,
            n=list(pipe.READS).index(phase),
            stage=phase,
        ).scalar_one()
        sid = op.insert(
            "argument_step",
            run_id=run.id,
            ai_run_id=run.ai_run_id,
            work_unit_id=unit,
            skill=pipe.SKILLS[phase],
            phase=phase,
            round=0,
            context_digest="synthetic",
            prompt_version=roles.VERSIONS[phase],
        )
    return SimpleNamespace(
        id=run.id,
        ai_run_id=run.ai_run_id,
        snapshot_id=run.snapshot_id,
        step=sid,
        phase=phase,
        unit=unit,
    )


def store(op, row, packet, records):
    response = {
        **{k: packet[k] for k in ("step_id", "snapshot_digest", "skill_version")},
        "covered": [s["alias"] for s in packet["context"]["sources"]],
        "uncovered": [],
        "records": records,
    }
    out = roles.validate(packet, response)
    pipe.persist(op, row, out)
    result_id = op.query(
        """WITH attempt AS (INSERT INTO work_attempt(unit_id,attempt_no,lease_until,ended_at,state)
           VALUES(:u,1,now(),now(),'SUCCEEDED') RETURNING id)
           INSERT INTO work_result(unit_id,attempt_id,digest,execution_status,quality_status)
           SELECT :u,id,:hash,'SUCCEEDED','VALIDATED' FROM attempt RETURNING id""",
        u=row.unit,
        hash=digest(out),
    ).scalar_one()
    op.query(
        "UPDATE argument_step SET accepted_result_id=:v WHERE id=:s",
        v=result_id,
        s=row.step,
    )


@pytest.fixture
def scenario(request, runtime):
    _, _, _, receipt = request.getfixturevalue("job")
    with runtime.db.connect() as db:
        row = db.execute(
            text("SELECT * FROM argument_run WHERE id=:r"), {"r": receipt["id"]}
        ).one()
        op = owner_workspace(db, row)
        plan = argument_scope.load_plan(op, row.plan_id)
        yield op, row, plan
        db.rollback()


def test_isolation_versions_and_links(scenario):
    op, run, plan = scenario
    first = pipe.view(op, run)
    assert not first["review_set"] and len(first["checks"]) == 7
    assert {x["status"] for x in first["checks"]} == {"not_run"}
    start = step(op, run, "draft")
    packet = pipe.packet(op, start, plan)
    records = result(packet, plan.payload["route"], "交付金额待核。")["output"][
        "records"
    ]
    store(op, start, packet, records)
    law = next(ref(s) for s in packet["context"]["sources"] if s["kind"] == "law")
    pre = step(op, run, "preread")
    packet = pipe.packet(op, pre, plan)
    assert packet["context"]["parts"] == []
    prescan = {
        "key": "I01",
        "kind": "precheck",
        "text": "清单待查交易对象",
        "gap": "交易对象待核",
        "refs": [law],
    }
    store(op, pre, packet, [prescan])
    review = step(op, run, "challenge")
    packet = pipe.packet(op, review, plan)
    assert [r["key"] for r in packet["context"]["parts"]] == ["P01"]
    store(
        op,
        review,
        packet,
        [challenge(), challenge("A02", text="如何证实交易对应？", risk="major")],
    )
    answer = step(op, run, "response")
    packet = pipe.packet(op, answer, plan)
    assert [r["key"] for r in packet["context"]["parts"]] == ["P01", "A01"]
    with pytest.raises(ValueError, match="INVALID_ROLE_RESULT"):
        store(op, answer, packet, [])
    with pytest.raises(ValueError, match="INVALID_ROLE_INPUT"):
        pipe.packet(op, step(op, run, "review"), plan)
    response = {
        "kind": "response",
        "key": "R01",
        "target": "A01",
        "choice": "gap",
        "refs": [],
        "text": "目前无法确定交易对应关系。",
    }
    store(op, answer, packet, [response])
    check = step(op, run, "review")
    packet = pipe.packet(op, check, plan)
    assert [r["key"] for r in packet["context"]["parts"]] == [
        "I01",
        "P01",
        "A01",
        "R01",
    ]
    assert pipe.packet(op, pre, plan)["context"]["parts"] == []
    checks = [
        {
            "key": f"Q{i:02}",
            "kind": "check",
            "text": "对应关系待核",
            "reason": "交易对象未核",
            "repair": "核对双方流水",
            "status": "insufficient",
            "dimension": dimension,
            "impact": "交付金额",
            "route": "verify_fact",
            "parts": ["I01", "P01", "A01", "R01"],
            "refs": [law],
        }
        for i, dimension in enumerate(roles.DIMENSIONS, 1)
    ]
    with pytest.raises(ValueError, match="INVALID_ROLE_RESULT"):
        store(op, check, packet, checks[:-1])
    assert not pipe.view(op, run)["review_set"]
    store(op, check, packet, checks)
    details = pipe.view(op, run)
    assert details["review_set"] and details["review_current"]
    assert [i["dimension"] for i in details["checks"]] == list(roles.DIMENSIONS)
    assert len(details["issues"]) == 1 and details["issues"][0]["severity"] == "major"
    assert len(details["issues"][0]["check_ids"]) == 7
    p, a, r = details["parts"]
    assert p["author"] == "C18" and a["author"] == "C19" and r["author"] == "C18"
    assert a["target_part_id"] == p["id"] and r["target_part_id"] == a["id"]
    assert (
        op.query(
            "SELECT count(*) FROM argument_check_part WHERE run_id=:r", r=run.id
        ).scalar_one()
        == 28
    )
    revised = response | {"text": "核对交易对方的账户。"}
    op.insert(
        "argument_part",
        run_id=run.id,
        snapshot_id=run.snapshot_id,
        stable_key="R01",
        author="lawyer",
        revision=2,
        previous_id=r["id"],
        target_part_id=a["id"],
        body=revised["text"],
        kind="response",
        payload=Jsonb(revised),
    )
    changed = pipe.view(op, run)
    assert not changed["review_current"] and changed["history"] == [r]
    assert changed["content_digest"] != details["content_digest"]
    assert changed["parts"][-1]["text"] == revised["text"]


def test_no_challenge_clean_review(scenario):
    op, run, plan = scenario
    draft = step(op, run, "draft")
    request = pipe.packet(op, draft, plan)
    claim = result(request, plan.payload["route"], "仅核对条款登记。")["output"][
        "records"
    ][0]
    law = claim["refs"][0]
    pre = step(op, run, "preread")
    store(
        op,
        pre,
        pipe.packet(op, pre, plan),
        [
            {
                "key": "I01",
                "kind": "precheck",
                "text": "核对登记版本",
                "gap": "",
                "refs": [law],
            }
        ],
    )
    assert pipe.packet(op, draft, plan) == request
    store(op, draft, request, [claim])
    challenge_step = step(op, run, "challenge")
    store(op, challenge_step, pipe.packet(op, challenge_step, plan), [])
    with pytest.raises(ValueError, match="INVALID_ROLE_INPUT"):
        pipe.packet(op, step(op, run, "response"), plan)
    review = step(op, run, "review")
    request = pipe.packet(op, review, plan)
    checks = [
        {
            "key": f"Q{i:02}",
            "kind": "check",
            "text": "登记范围一致",
            "reason": "已核对条款版本",
            "repair": "",
            "status": "pass",
            "dimension": dimension,
            "impact": "法源定位",
            "route": "none",
            "parts": ["I01", "P01"],
            "refs": [law],
        }
        for i, dimension in enumerate(reversed(roles.DIMENSIONS), 1)
    ]
    store(op, review, request, checks)
    checked = pipe.view(op, run)
    assert checked["review_current"] and not checked["issues"]
    assert len(checked["parts"]) == len(checked["preread"]) == 1
    assert [r["dimension"] for r in checked["checks"]] == list(roles.DIMENSIONS)
    assert {r["status"] for r in checked["checks"]} == {"pass"}


def test_supplement_compares_stable_sources_and_hides_removed_context():
    from tests.test_argument_roles import context

    before = context()
    for i, s in enumerate(before["sources"]):
        s["id"] = str(i)
    after = {**before, "sources": [dict(s) for s in before["sources"]]}
    after["sources"][2]["alias"] = "E03"
    after["sources"].append(before["sources"][2] | {"id": "added", "text": "补充凭证"})
    assert pipe.comparable(before, after)
    assert pipe.changes(before, after) == [
        {"before": None, "after": "E01", "change": "新增"}
    ]
    after["sources"].pop(2)
    assert not pipe.comparable(before, after)
    assert not pipe.comparable(before, before | {"opponent": "更换相对方"})
