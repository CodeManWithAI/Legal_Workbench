"""AT-115。全部是合成定位和声明，不联网，也不用于法律适用判断。"""

from uuid import uuid4

import pytest
from caseaxis import legal_citations as citations
from caseaxis.protocol import Problem
from sqlalchemy import text

from database.migrate import migrate
from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import add, post

LAW = {
    "kind": "law",
    "title": "模拟规范",
    "region": "全国",
    "authority": "模拟发布机关",
    "locator": "第十二条",
    "number": "模拟字〔2020〕2号",
    "version": "2020修订版",
    "url": "https://flk.npc.gov.cn/detail?id=synthetic#article-12",
    "published": "2020-04-01",
    "effective": "2020-06-01",
    "expires": "2023-01-01",
    "conditions": "仅用于合成规则适用范围测试",
    "as_of": "2021-06-01",
    "retain": True,
    "verified": True,
}
CASE = {
    "kind": "case",
    "title": "模拟裁判",
    "region": "北京",
    "authority": "模拟法院",
    "number": "模拟案号",
    "version": "公开版",
    "locator": "裁判理由第 3 段",
    "url": "https://www.court.gov.cn/synthetic.html",
    "published": "2020-06-01",
    "as_of": "2021-06-01",
    "similarity": "均涉及款项交付",
    "difference": "交付方式不同",
    "retain": True,
    "verified": True,
}


@pytest.mark.parametrize(
    "url",
    [
        "http://www.gov.cn/law.html",
        "https://www.gov.cn.evil.test/law.html",
        "https://user@www.gov.cn/law.html",
        "https://www.gov.cn:443/law.html",
        "https://www.gov.cn/law.html?token=x",
        "https://www.gov.cn/path#access_token=z",
        "https://www.gov.cn/?id=3",
        "https://www.gov.cn/path?url=https://other.test",
        "https://www.gov.cn\\@other.test/page",
        "https://www.pkulaw.com/doc",
        "https://www.gov.cn/foo%0a",
        "https://www.gov.cn/law.html\n",
    ],
)
def test_unapproved_source(url):
    with pytest.raises(Problem):
        citations.validate(dict(LAW, url=url))


@pytest.mark.parametrize(
    "patch",
    [
        {"approved": True},
        {"reviewer": "别人的姓名"},
        {"request_id": "x"},
        {"retain": False},
        {"verified": 1},
        {"conflict": "false"},
        {"kind": "report"},
        {"as_of": "2021-04-31"},
        {"effective": "20200601"},
        {"expires": "2020-06-01"},
        {"全文": "不能保存"},
        {"authority": "甲" * 121},
        {"region": ""},
    ],
)
def test_declaration_cannot_grant_permission(patch):
    with pytest.raises(Problem):
        citations.validate(LAW | patch)


@pytest.mark.parametrize(
    "source,field",
    [
        (LAW, "effective"),
        (LAW, "locator"),
        (LAW, "number"),
        (LAW, "conditions"),
        (LAW, "version"),
        (LAW, "authority"),
        (LAW, "url"),
        (LAW, "published"),
        (CASE, "published"),
        (CASE, "difference"),
        (CASE, "similarity"),
        (CASE, "number"),
    ],
)
def test_missing_selected_version_or_case_context(source, field):
    item = citations.validate(source | {field: ""})
    assert not citations.issues(citations.validate(source))
    assert citations.issues(item)


def test_time_conflict():
    for patch in ({"conflict": True}, {"as_of": "2020-05-31"}, {"as_of": "2023-01-01"}):
        assert citations.issues(citations.validate(LAW | patch))
    assert not citations.issues(citations.validate(LAW | {"as_of": "2020-06-01"}))
    assert citations.issues(citations.validate(CASE | {"as_of": "2019-12-31"}))


@pytest.fixture(scope="module")
def upgraded(space):
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v14_legal")
    return space[1]


def save(lead, case, payload, expected=200, key=None):
    r = lead.client.post(
        case + "/legal/citations", json=payload, headers=headers(lead, key=key)
    )
    return data(r, expected) if expected == 200 else r.status_code


def test_history_and_verification(accounts, upgraded):
    lead = accounts["lead"]
    case = new(lead)
    old = save(lead, case, LAW)
    assert old["approved"] and old["state"] == "已核验"
    assert old["reviewer"] and old["verified_at"]
    revised = dict(LAW, version="修订说明", previous_id=old["id"])
    changed = save(lead, case, revised)
    assert changed["state"] == "待核" and not changed["approved"]
    assert save(lead, case, revised, 409) == 409
    final = save(lead, case, revised | {"previous_id": changed["id"]})
    assert final["approved"] and final["revision"] == 3
    assert final["chain_id"] == old["chain_id"]
    rows = info(lead, case + "/legal/status")["citations"]
    assert len(rows) == 3 and [r for r in rows if r["approved"]] == [final]
    original = next(r for r in rows if r["id"] == old["id"])
    assert original["version"] == LAW["version"] and original["state"] == "已替代"
    assert not original["current"] and original["verified_at"] == old["verified_at"]
    assert save(lead, new(lead), dict(LAW, previous_id=final["id"]), 404) == 404
    assert save(lead, case, dict(CASE, previous_id=final["id"]), 409) == 409
    with upgraded.connect() as db:
        assert not db.scalar(
            text("SELECT count(*) FROM retrieval_pack WHERE case_id=:c"),
            {"c": case.split("/")[-1]},
        )
        logs = db.execute(
            text("SELECT details,result_ref FROM case_audit WHERE case_id=:c"),
            {"c": case.split("/")[-1]},
        ).all()
        assert logs and LAW["url"] not in str(logs)


@pytest.mark.parametrize("change", [{"version": "模拟不同版本"}, {"conflict": True}])
def test_sibling_editions_block_use_and_replay_is_idempotent(
    accounts, upgraded, change
):
    lead = accounts["lead"]
    case = new(lead)
    key = uuid4()
    first = save(lead, case, LAW, key=key)
    assert first["approved"]
    assert save(lead, case, LAW, key=key)["id"] == first["id"]
    alternate = LAW | change
    assert save(lead, case, alternate, 409, key=key) == 409
    assert not save(lead, case, alternate)["approved"]
    rows = info(lead, case + "/legal/status")["citations"]
    assert len(rows) == 2
    for row in rows:
        assert not row["approved"] and row["state"] == "待核"
        assert any("冲突" in issue for issue in row["issues"])
    assert not save(lead, case, LAW, key=key)["approved"]
    assert save(lead, case, dict(LAW, as_of="2020-07-01"))["approved"]


def test_missing_conflicted_online_only(accounts, upgraded):
    lead = accounts["lead"]
    case = new(lead)
    for patch in (
        {"retain": False},
        {"approved": True},
        {"url": "https://www.pkulaw.com/detail"},
    ):
        assert save(lead, case, LAW | patch, 400) in (400, 422)
    assert not info(lead, case + "/legal/status")["citations"]
    assert not save(lead, case, LAW | {"as_of": "2019-12-31"})["approved"]
    assert not save(lead, case, LAW | {"conflict": True})["approved"]
    missing = save(lead, case, CASE | {"difference": ""})
    assert missing["state"] == "待核" and missing["issues"]
    assert not missing["verified_at"]
    first = save(lead, case, dict(CASE, verified=False, previous_id=missing["id"]))
    assert not first["approved"]
    final = save(lead, case, dict(CASE, previous_id=first["id"]))
    assert final["approved"] and final["difference"] == CASE["difference"]


def test_recheck_handover(accounts, upgraded):
    lead, successor, helper = (accounts[k] for k in ("lead", "successor", "assistant"))
    case = new(lead)
    add(lead, case, "assistant", helper)
    assert save(helper, case, LAW, 403) == 403
    old = save(lead, case, LAW)
    post(
        lead,
        case + "/handover",
        {
            "new_lead_id": data(successor.session())["membership_id"],
            "reason": "模拟交接",
        },
        info(lead, case)["revision"],
        "handover",
    )
    assert lead.client.get(case + "/legal/status").status_code in (403, 404)
    assert not info(successor, case + "/legal/status")["citations"]
    assert save(successor, case, dict(LAW, previous_id=old["id"]), 404) == 404
