"""AR03。原件、确认事实、要件、预检、派发、回查使用真实隔离库，仅生成回执为合成。"""

import io

from caseaxis import argument_roles, argument_scope, argument_worker
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas
from sqlalchemy import text

from tests import test_org_library as library
from tests.test_argument_roles import ref
from tests.test_arguments import db19, enable, ready  # noqa: F401  注册模块级隔离库与功能开关
from tests.test_case_commands import info
from tests.test_case_team import post
from tests.test_legal_citations import LAW, save
from tests.test_org_drafts import approve, submit_draft
from tests.test_org_facts import propose

QUOTES = ("借条记载64万元。", "回单记载57万元。", "范围外材料记载13万元。")
ROUTE = {
    "route_id": "local-verified",
    "model": "ar03-offline-r21",
    "version": "r21",
    "binding": "f" * 64,
    "input_limit": 48000,
    "output_limit": 8000,
    "timeout": 120,
}


def amount_files():
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    for i, quote in enumerate(QUOTES):
        buf = io.BytesIO()
        pdf = canvas.Canvas(buf, invariant=1, pagesize=(600, 800))
        pdf.setFont("STSong-Light", 16)
        pdf.drawString(65, 740, "合成 · 论证回归")
        pdf.drawString(65, 655, quote)
        pdf.save()
        yield f"合成凭证{i}.pdf", buf.getvalue(), []


def evidence(kit):
    lead, _, _, root, _, items = kit
    units = []
    for item, quote in zip(items, QUOTES, strict=True):
        unit = library.make_unit(lead, root, item, quote=quote)
        library.review(lead, root, item, unit)
        units.append(unit)
    entries = approve(lead, root, submit_draft(lead, root, [[unit] for unit in units]))[
        "entries"
    ]
    parts = [info(lead, root + "/entries/" + e)["record"]["parts"][0] for e in entries]
    part = next(p for p in parts if p["unit_id"] == units[0])
    prop = propose(lead, root, part["id"], "借条载明的金额")
    entry = {"statement": QUOTES[0], "uses": [prop["use"]], "amount": "640000.00"}
    pending = post(
        lead, root + "/propositions/" + prop["id"] + "/facts", entry, 1, expected=201
    )
    fact = post(
        lead,
        root + "/facts/" + pending["id"] + "/decisions",
        entry
        | {"decision": "律师确认", "reason": "核对原件", "scope": "仅确认文书记载"},
        1,
    )
    return units, fact["id"]


def result(packet, route, message):
    ctx = packet["context"]
    row = ctx["rows"][0]
    record = {
        "key": "P01",
        "kind": "claim",
        "text": message,
        "element": row["alias"],
        "burden": row["burden"],
        "alternative": "可能涉及其他款项",
        "condition": "以交易对应为限",
        "gap": "需核对其他收款凭证",
        "refs": [ref(s) for s in ctx["sources"] if s["kind"] != "element"],
    }
    return {
        "model": route["model"],
        "version": route["version"],
        "input_tokens": 2300,
        "output_tokens": 625,
        "output": {
            **{k: packet[k] for k in ("step_id", "snapshot_digest", "skill_version")},
            "records": [record],
            "covered": [s["alias"] for s in ctx["sources"]],
            "uncovered": [],
        },
    }


def test_originals_to_worker(accounts, space, runtime, request, monkeypatch):
    monkeypatch.setattr(library, "material", amount_files)
    kit = library.prepare_kit(accounts, space, runtime, request)
    lead, assistant, case, root, _, _ = kit
    units, fact = evidence(kit)
    citation = save(lead, case, LAW)
    path = root + "/arguments"
    monkeypatch.setattr(argument_scope, "local_route", lambda: ROUTE)
    messages = [
        ("借条记载64万元，回单记载57万元，差额7万元待核。", "AWAITING_REVIEW"),
        ("记载差额8万元待核。", "BLOCKED"),
        ("对方正式答辩，否认交付。", "BLOCKED"),
    ]
    for message, expected in messages:
        calls = []

        def generate(packet, route, timeout=120, message=message, calls=calls):
            calls.append(packet)
            return result(packet, route, message)

        monkeypatch.setattr(argument_roles, "generate", generate)
        req = ready(
            lead,
            case,
            citation,
            fact_ids=[fact],
            support_ids=[units[0]],
            counter_ids=[units[1]],
        )
        plan = post(
            lead,
            path + "/plans",
            req | {"route_id": "local-verified"},
            None,
            expected=201,
        )
        assert plan["can_start"] and not calls
        assert plan["differences"] == [
            {
                "element": "M01",
                "refs": ["E01", "E02"],
                "difference_yuan": "70000.00",
                "status": "pending_verification",
            }
        ]
        body = {"plan_id": plan["plan_id"], "digest": plan["digest"], "confirmed": True}
        run = post(lead, path + "/runs", body, None, expected=202)
        assert run["state"] == "QUEUED" and not calls
        assert argument_worker.tick(runtime)
        assert len(calls) == 1
        ctx = calls[0]["context"]
        assert ctx["side"] == "respondent" and not ctx["actual_statements"]
        assert QUOTES[2] not in str(ctx) and units[2] not in str(ctx)
        assert {s["text"] for s in ctx["sources"] if s["kind"] == "evidence"} == set(
            QUOTES[:2]
        )
        assert [s["text"] for s in ctx["sources"] if s["kind"] == "fact"] == [QUOTES[0]]
        url = path + "/runs/" + run["id"]
        detail = info(lead, url)
        assert detail["differences"] == plan["differences"]
        assert not detail["can_approve"] and detail["review_status"] == "not_run"
        assert detail["state"] == expected, detail["stop_reason"]
        assert (
            not detail["actual_statements"] and detail["costs"]["settled"] == "0.000000"
        )
        if expected == "AWAITING_REVIEW":
            assert [p["text"] for p in detail["parts"]] == [message]
            for alias in detail["parts"][0]["refs"]:
                loc = url + "/sources/" + alias
                assert info(lead, loc) == next(
                    s for s in plan["sources"] if s["alias"] == alias
                )
                assert assistant.client.get(loc).status_code in (403, 404)
        else:
            assert not detail["parts"] and message not in str(detail)
            with space[1].connect() as db:
                assert not db.scalar(
                    text("SELECT 1 FROM argument_part WHERE run_id=:id"),
                    {"id": run["id"]},
                )
