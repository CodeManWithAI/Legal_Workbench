"""仅在测试库检查发布、确认、旧案与依赖更新。"""

from uuid import uuid4

import pytest
from caseaxis.cause_catalog import BUILTINS, CATALOG, NAMES
from sqlalchemy import text

from database.migrate import migrate
from scripts.diagnose import check_postgres
from tests.support import CASES
from tests.test_case_commands import body, data, headers, info, new
from tests.test_case_team import add, post
from tests.test_reasoning import draft

PACKS = "/api/v1/rule-packs"
OPTIONS = "/api/v1/case-options"
VERSION = "v21_cause_packs"


def choose(lead, code):
    kind = next(k for k, group in CATALOG.items() if code in group)
    stamp = info(lead, OPTIONS)["cause_catalog"]["stamp"]
    return {
        "case_type": kind,
        "cause": NAMES[code],
        "confirm_cause": {"code": code, "stamp": stamp},
    }


def patch(lead, path, change, rev, status=200):
    result = lead.client.patch(path, json=change, headers=headers(lead, rev))
    if status != 200:
        assert result.status_code == status
        return
    return data(result)


@pytest.fixture(scope="module")
def installed(space, accounts, runtime):
    name, _ = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "v18_reasoning")
    b = accounts["lead"]
    assert (
        info(b, OPTIONS)["cause_catalog"]["causes"]
        and "packs" not in info(b, OPTIONS)["cause_catalog"]
    )
    legacy = new(b)
    patch(b, legacy, {"cause": "旧案自录名称"}, 1)
    for _ in range(2):
        migrate(name, VERSION)
        check_postgres(runtime)
    with runtime.db.connect() as db:
        for table in ["rule_pack_event", "case_rule_profile"]:
            assert db.scalar(
                text("""SELECT has_table_privilege(:t,'INSERT')
              AND NOT has_table_privilege(:t,'DELETE')
              AND NOT has_any_column_privilege(:t,'UPDATE')"""),
                {"t": table},
            )
    return legacy


def test_upgrade_and_scope(installed, accounts):
    lead, admin, assist = (accounts[k] for k in ("lead", "admin", "assistant"))
    case = installed
    assert info(lead, case)["cause"] == "旧案自录名称"
    assert not info(lead, case)["rules"]["history"]
    patch(lead, case, {"goal": "保留原案由"}, 2)
    assert not info(lead, case)["rules"]["history"]
    assert len(NAMES) == sum(map(len, CATALOG.values())) == 29
    divorce = next(p for p in BUILTINS if p["name"] == "离婚案件综合核查")
    assert divorce["causes"] == ["14", "15", "22.1"]
    assert "子女抚养" in divorce["relation"]
    assert "共同财产" in divorce["element"]
    assert lead.client.get(PACKS).status_code == 403
    assert lead.client.post(PACKS, json={}, headers=headers(lead, 0)).status_code == 403
    assert info(admin, OPTIONS)["pack_admin"]
    assert admin.client.get(case).status_code == 404
    add(lead, case, "assistant", assist)
    assert "rules" not in info(assist, case)
    patch(assist, case, choose(lead, "88"), 4, 403)
    p = body(lead) | choose(lead, "88")
    for change, status in [
        ({"case_type": "劳动争议"}, 400),
        ({"cause": "离婚纠纷"}, 400),
        ({"lead_id": data(accounts["successor"].session())["membership_id"]}, 403),
    ]:
        assert (
            lead.client.post(CASES, json=p | change, headers=headers(lead)).status_code
            == status
        )
    assert info(lead, case)["cause"] == "旧案自录名称"


def test_confirmation_and_matrix(installed, accounts):
    lead = accounts["lead"]
    payload = body(lead) | choose(lead, "108.3")
    h = headers(lead)
    created = data(lead.client.post(CASES, json=payload, headers=h), 201)
    assert created == data(lead.client.post(CASES, json=payload, headers=h), 201)
    case = CASES + "/" + created["id"]
    current = info(lead, case)["rules"]["history"]
    assert len(current) == 1 and len(current[0]["packs"]) >= 2
    path = case + "/organization/reasoning"
    board = info(lead, path)
    assert "民间借贷专项核查" in board["suggestions"][0]["advice"]
    row = post(lead, path, draft(board), None)
    patch(lead, case, {"goal": "目标调整"}, 1)
    assert info(lead, path)["rows"][0]["state"] == "DRAFT"
    patch(lead, case, choose(lead, "88"), 2)
    updated = info(lead, case)["rules"]
    assert (
        len(updated["history"]) == 2
        and updated["history"][0]["impact"]["elements"] == 1
    )
    board = info(lead, path)
    assert any("买卖合同履行核查" in s["advice"] for s in board["suggestions"])
    assert board["rows"][0]["state"] == "STALE"
    target = path + "/" + row["id"]
    req = {"version": board["version"], "decision": "reject", "reason": "待核实"}
    assert (
        lead.client.post(
            target + "/decision", json=req, headers=headers(lead, 1)
        ).status_code
        == 412
    )
    post(lead, target + "/edit", draft(board), 1)
    assert info(lead, path)["rows"][0]["state"] == "DRAFT"
    patch(lead, case, {"case_type": "劳动争议"}, 3)
    assert info(lead, case)["cause"] is None
    assert not info(lead, case)["rules"]["history"][0]["packs"]


def test_publication_and_rebinding(installed, accounts, monkeypatch):
    b, lead = accounts["admin"], accounts["lead"]
    pid = str(uuid4())
    content = {k: v for k, v in BUILTINS[0].items() if k not in ("version", "id")}
    content.update(name="本所专项", causes=["88"], effective="2026-01-01")
    save = {"id": pid, "action": "save", "content": content}
    h = headers(b, 0)
    result = data(b.client.post(PACKS, json=save, headers=h))
    assert data(b.client.post(PACKS, json=save, headers=h)) == result
    assert (
        b.client.post(PACKS, json=save | {"id": str(uuid4())}, headers=h).status_code
        == 409
    )
    assert (
        b.client.post(
            PACKS,
            json=save | {"content": content | {"causes": ["bad"]}},
            headers=headers(b, 1),
        ).status_code
        == 400
    )

    def run(action, rev, expected=200):
        p = save if action == "save" else {"id": pid, "action": action}
        r = b.client.post(PACKS, json=p, headers=headers(b, rev))
        assert r.status_code == expected

    def active():
        return [
            p for p in info(lead, OPTIONS)["cause_catalog"]["packs"] if p["id"] == pid
        ]

    case = new(lead)
    before = choose(lead, "88")
    run("publish", 1, 409)
    run("submit", 0, 412)
    run("submit", 1)
    run("return", 2)
    run("save", 3)
    run("submit", 4)
    run("approve", 5)
    assert not active()
    run("publish", 6)
    assert active()[0]["version"] == 1
    patch(lead, case, before, 1, 412)
    assert not info(lead, case)["rules"]["history"][0]["packs"]
    patch(lead, case, choose(lead, "88"), 1)
    content.update(effective="2099-01-01", name="二版专项")
    for rev, action in enumerate(["save", "submit", "approve", "publish"], 7):
        run(action, rev)
    assert active()[0]["version"] == 1
    monkeypatch.setattr("caseaxis.rule_packs.today", lambda: "2099-01-01")
    assert active()[0]["version"] == 2
    patch(lead, case, {"stage": "二审"}, 2)

    def versions():
        return [
            p["version"]
            for record in info(lead, case)["rules"]["history"]
            for p in record["packs"]
            if p["id"] == pid
        ]

    assert versions() == [1]
    patch(lead, case, choose(lead, "88"), 3)
    assert versions() == [2, 1]
    run("disable", 11)
    assert not active() and versions() == [2, 1]
    run("enable", 12)
    assert (
        active() and len([e for e in info(b, PACKS)["history"] if e["id"] == pid]) == 13
    )


def test_stale_strategy(installed, accounts, runtime, monkeypatch):
    from caseaxis import argument_scope

    from tests.test_argument_amounts import ROUTE
    from tests.test_strategy import decided, plan

    for flag in ("ARGUMENTS", "ARGUMENT_STANDARD", "STRATEGIES"):
        monkeypatch.setenv("CASEAXIS_" + flag, "1")
    monkeypatch.setattr(argument_scope, "local_route", lambda: ROUTE)
    lead = accounts["lead"]
    case = new(lead)
    url = decided(lead, case, runtime, monkeypatch)
    view = info(lead, url)
    post(
        lead,
        url + "/versions",
        plan(view) | {"reason": "核对版本影响", "confirmed": True},
        1,
        expected=201,
    )
    patch(lead, case, choose(lead, "108.3"), info(lead, case)["revision"])
    latest = info(lead, case)["rules"]["history"][0]
    assert latest["impact"]["strategies"] == 1 and latest["impact"]["reports"] == 1
    assert info(lead, case + "/organization/reasoning")["rows"][0]["state"] == "STALE"
    assert lead.client.get(url).status_code == 412


def test_firm_boundaries(installed, accounts, space):
    from caseaxis.rule_packs import library

    from tests.test_cases import extra

    admin = accounts["admin"]
    payload = {
        "id": str(uuid4()),
        "action": "save",
        "content": {k: v for k, v in BUILTINS[0].items() if k not in ("id", "version")},
    }
    data(admin.client.post(PACKS, json=payload, headers=headers(admin, 0)))
    with space[1].begin() as db:
        foreign = extra(db, external=True)
        firm = db.scalar(
            text("SELECT firm_id FROM case_file WHERE id=:c"), {"c": foreign}
        )
        assert payload["id"] not in library(db, firm)
    assert accounts["lead"].client.get(CASES + "/" + foreign).status_code == 404
