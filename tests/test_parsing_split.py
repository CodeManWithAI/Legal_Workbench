"""AT-11、AT-42。以真实 PDF 的拆分起点为依据，调整边界并逐件回查。"""

import io
from hashlib import sha256

import pytest
from caseaxis import parse_formats, parse_jobs
from sqlalchemy import text

from tests.test_case_team import add
from tests.test_intake_flow import headers, info, post
from tests.test_org_access import grant
from tests.test_org_drafts import approve, structure
from tests.test_org_facts import fact_input, propose
from tests.test_org_library import review, search
from tests.test_parsing import receive, start
from tests.test_parsing_impacts import accept_text


def _pdf():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    data = io.BytesIO()
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    doc = canvas.Canvas(data)
    for line in ("借款合同", "转账回单", "送达地址见附件", "催告函"):
        doc.setFont("STSong-Light", 24)
        doc.drawString(80, 660, line)
        doc.showPage()
    doc.save()
    return data.getvalue()


def _adjust(assistant, root, draft, groups):
    return post(
        assistant,
        root + "/drafts/" + draft["id"] + "/revisions",
        structure(groups),
        draft["revision"],
    )


def _refuse(runtime, lead, root, actor, draft, status):
    result = actor.client.post(
        root + "/drafts/" + draft["id"] + "/decisions",
        json={"decision": "已确认", "reason": "核对拆分范围"},
        headers=headers(actor, draft["revision"]),
    )
    assert result.status_code == status
    assert search(lead, root, view="entries")["total"] == 0
    with runtime.db.connect() as db:
        assert db.execute(
            text("SELECT action,outcome FROM case_audit WHERE request_id=:rid"),
            {"rid": result.json()["request_id"]},
        ).one() == ("org_decide", "deny")


@pytest.mark.parametrize("lawyer", ["lead", "counsel"])
def test_pdf_split(request, monkeypatch, lawyer):
    if not request.config.getoption("--live") or not all(
        p.is_file() for p in parse_formats.executor("pdf")
    ):
        pytest.skip("通过 --live 在本机 PDF 解析器上验证拆分")
    runtime = request.getfixturevalue("runtime")
    accounts = request.getfixturevalue("accounts")
    raw = _pdf()
    lead, assistant, parsing, body, (path,) = receive(
        accounts, runtime, monkeypatch, [("模拟三件合卷.pdf", raw)]
    )
    case = parsing.removesuffix("/parsing")
    root = case + "/organization"
    member = info(lead, path.split("/items/")[0])["uploader_id"]
    grant(lead, case, member, "read_original")
    grant(lead, case, member, "edit_split")
    run = start(lead, parsing, body)["runs"][0]["id"]
    for _ in range(5):
        assert parse_jobs.process_one(runtime)
    result = info(assistant, parsing + "/runs/" + run)
    assert result["status"] == "SUCCEEDED"
    units = result["units"]
    assert [u["location"]["page"] for u in units] == [1, 2, 3, 4]
    suggested = []
    titles = []
    for unit in units:
        for candidate in unit["candidates"]:
            if candidate["kind"] == "SPLIT":
                titles.append(candidate["value"])
                suggested.append([])
        uid = accept_text(lead, parsing, unit)
        review(lead, root, result["item_id"], uid)
        suggested[-1].append(uid)
    assert titles == ["借款合同", "转账回单", "催告函"]
    (contract,), (receipt, address), (letter,) = suggested
    draft = post(
        assistant,
        root + "/drafts",
        structure(suggested) | {"submit": False},
        None,
        expected=201,
    )
    # 助理核对后把送达地址从回单末尾移至催告函之前。
    adjusted = [[contract], [receipt], [address, letter]]
    pending = _adjust(assistant, root, draft, adjusted)
    _refuse(runtime, lead, root, assistant, pending, 403)
    actor = accounts[lawyer]
    if lawyer == "counsel":
        counsel = add(lead, case, lawyer, actor)
        grant(lead, case, counsel, "read_original")
        permission = grant(lead, case, counsel, "confirm_split")
        deferred = post(
            actor,
            root + "/drafts/" + pending["id"] + "/decisions",
            {"decision": "暂不拆分", "reason": "复核送达地址"},
            pending["revision"],
        )
        assert search(lead, root, view="entries")["total"] == 0
        current = _adjust(assistant, root, deferred, adjusted)
        post(
            lead,
            case + "/grants/" + permission["id"] + "/revoke",
            {"reason": "模拟收回确认权"},
            1,
            "revoke",
            permission["id"],
        )
        _refuse(runtime, lead, root, actor, current, 403)
        grant(lead, case, counsel, "confirm_split")
        _refuse(runtime, lead, root, actor, pending, 412)
        pending = current
    entries = approve(actor, root, pending)["entries"]
    assert len(entries) == search(lead, root, view="entries")["total"] == 3
    refs = []
    for entry, group in zip(entries, adjusted, strict=True):
        record = info(lead, root + "/entries/" + entry)["record"]
        assert record["units"] == group
        for part, uid in zip(record["parts"], group, strict=True):
            ref = root + "/refs/" + part["id"]
            located = info(lead, ref)
            page = len(refs) + 1
            assert located["part"]["unit_id"] == uid
            assert located["part"]["page"] == page
            assert located["part"]["location"] == units[page - 1]["location"]
            assert located["original"]["sha256"] == sha256(raw).hexdigest()
            refs.append(ref)
    if lawyer == "lead":
        prop = propose(lead, root, refs[0].split("/")[-1], "是否交付借款")
        payload = fact_input([prop["use"]])
        fact = post(
            lead,
            root + "/propositions/" + prop["id"] + "/facts",
            payload,
            1,
            expected=201,
        )
        url = root + "/facts/" + fact["id"]
        before = info(lead, url)["record"]
        refused = assistant.client.post(
            url + "/decisions",
            headers=headers(assistant, fact["revision"]),
            json=payload
            | {
                "amount": "1",
                "decision": "律师确认",
                "reason": "越权核定",
                "scope": "陈述事实",
            },
        )
        assert refused.status_code == 403 and info(lead, url)["record"] == before
    post(
        actor, root + "/entries/" + entries[-1] + "/withdrawals", {"reason": "重核"}, 1
    )
    assert search(lead, root, view="entries")["total"] == 2
    assert [info(lead, ref)["history"] for ref in refs] == [False, False, True, True]
    version = body["items"][0]["file_version_id"]
    original = lead.client.get(path + "/original?file_version_id=" + version)
    assert original.content == raw
    assert original.headers["X-File-SHA256"] == sha256(raw).hexdigest()
    with runtime.db.connect() as db:
        actions = list(
            db.scalars(
                text("""SELECT action FROM case_audit WHERE case_id=:cid AND outcome='ok'
                 AND action IN ('org_decide','org_withdraw')"""),
                {"cid": case.split("/")[-1]},
            )
        )
    assert actions.count("org_decide") == (2 if lawyer == "counsel" else 1)
    assert actions.count("org_withdraw") == 1
