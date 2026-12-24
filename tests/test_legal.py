"""真实隔离事务与合成平台回执。不对外发请求。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from caseaxis import legal_policy as policy
from caseaxis import pkulaw
from caseaxis.legal_dispatch import settle
from sqlalchemy import text

from database.migrate import migrate
from tests.test_case_commands import data, headers, info, new
from tests.test_case_team import add, post

B = {
    "kind": "law",
    "topic": policy.TOPICS[0],
    "region": "全国",
    "as_of": "2020-01-01",
    "level": "L1",
    "limit": 50,
}


@pytest.fixture(scope="module")
def upgraded(space, accounts):
    assert space[0].startswith("caseaxis_test_")
    migrate(space[0], "v14_legal")
    return space[1]


@pytest.fixture()
def env(monkeypatch, accounts, upgraded):
    lead = accounts["lead"]
    root = new(lead) + "/legal"
    calls = []
    monkeypatch.delenv("CASEAXIS_LEGAL_MCP", raising=False)
    monkeypatch.setattr(
        pkulaw, "invoke", lambda *p: calls.append(p) or {"status": "unknown"}
    )
    monkeypatch.setattr(
        pkulaw, "balance", lambda *p: calls.append(p) or {"total": 16000}
    )
    return lead, root, calls


@pytest.fixture()
def allowed(env, monkeypatch):
    q = policy.Quote(
        uuid4().hex,
        "v1",
        50,
        50,
        datetime.now(UTC) + timedelta(hours=1),
        100,
        0,
        False,
        True,
        True,
        True,
    )
    monkeypatch.setattr(
        policy,
        "binding",
        lambda op: policy.Binding("bound", "SYNTHETIC_TOKEN", "积分受阻", "测试"),
    )
    monkeypatch.setattr(policy, "verified_quote", lambda *p: q)
    return q


def send(b, root, path="preview", payload=B, key=None, expected=200):
    r = b.client.post(root + "/" + path, headers=headers(b, key=key), json=payload)
    assert r.status_code == expected, (r.status_code, r.text[:200])
    return data(r) if expected == 200 else None


def confirm(b, root, p, body=B, **kw):
    return send(
        b, root, "confirm", dict(body, preview_id=p["id"], confirmed=True), **kw
    )


def test_closed(env, accounts):
    b, root, calls = env
    add(b, root[:-6], "assistant", accounts["assistant"])
    send(accounts["assistant"], root, expected=403)
    p = send(b, root)
    assert not p["can_send"] and p["state"] == "未配置"
    assert confirm(b, root, p)["spent"] is None
    assert send(b, root, "balance", {})["total"] is None
    assert not calls


@pytest.mark.parametrize(
    "patch",
    [
        {"level": "L2"},
        {"level": None},
        {"topic": "某某案 1234"},
        {"region": "北京 账号"},
        {"kind": "detail"},
        {"amount": 300},
        {"pack_id": "附件"},
        {"limit": True},
        {"as_of": "2999-05-05"},
    ],
)
def test_outbound(env, allowed, patch):
    b, root, calls = env
    send(b, root, payload=B | patch, expected=422)
    assert not calls


@pytest.mark.parametrize(
    "patch",
    [
        {"price": 51},
        {"gifts": 49},
        {"case_limit": 0},
        {"version": ""},
        {"purchased": 1},
        {"no_fallback": False},
        {"no_overdraft": False},
        {"authorized": False},
        {"expires": datetime.now(UTC) - timedelta(minutes=1)},
    ],
)
def test_block(env, allowed, patch, monkeypatch):
    b, root, calls = env
    monkeypatch.setattr(policy, "verified_quote", lambda *p: replace(allowed, **patch))
    p = send(b, root)
    assert not p["can_send"]
    assert confirm(b, root, p)["state"] in ("积分受阻", "未授权")
    assert not calls


def test_changed(env, allowed, monkeypatch):
    b, root, calls = env
    p = send(b, root)
    assert p["can_send"]
    assert confirm(b, root, p, dict(B, region="上海"))["state"] == "已失效"
    p = send(b, root)
    send(b, root, "cancel", {"preview_id": p["id"]})
    assert confirm(b, root, p)["state"] == "已取消"
    p = send(b, root)
    monkeypatch.setattr(policy, "verified_quote", lambda *a: replace(allowed, price=49))
    assert confirm(b, root, p)["state"] == "已失效"
    p = send(b, root)
    monkeypatch.setattr(policy, "binding", lambda op: policy.Binding())
    assert confirm(b, root, p)["state"] == "已失效"
    assert not calls


def proof(p, amount=35):
    return {
        "status": "success",
        "receipt": {
            "request_id": p["id"],
            "id": "synthetic",
            "gift": amount,
            "cash": 0,
            "purchased": 0,
        },
    }


def test_once(env, allowed, upgraded, runtime):
    b, root, calls = env
    p = send(b, root)
    key = uuid4()
    assert confirm(b, root, p, key=key)["held"] == 50
    assert confirm(b, root, p, key=key)["state"] == "待对账"
    assert confirm(b, root, p)["spent"] is None
    assert len(calls) == 1 and calls[0][1] == {
        "tool": p["tool"],
        "arguments": p["arguments"],
    }
    assert not send(b, root)["can_send"]
    path = root + "/receipts/" + p["id"]
    runtime.db.dispose()
    assert info(b, path)["held"] == 50
    settle(runtime, p["id"], proof(p, 51))
    assert info(b, path)["held"] == 50
    settle(runtime, p["id"], proof(p))
    settle(runtime, p["id"], proof(p, 6))
    res = info(b, path)
    assert res["spent"] == 35 and res["held"] == 0 and not res["items"]
    with upgraded.connect() as conn:
        events = conn.scalars(
            text("SELECT kind FROM legal_point_event WHERE request_id=:r"),
            {"r": p["id"]},
        )
        assert sorted(events) == ["dispatch", "reserve", "settle", "unknown"]
        rows = str(
            conn.execute(
                text("SELECT details,result_ref FROM case_audit WHERE case_id=:c"),
                {"c": root.split("/")[-2]},
            ).all()
        )
        assert p["query"] not in rows and "SYNTHETIC_TOKEN" not in rows


def test_parallel(env, allowed):
    b, root, calls = env
    other = new(b) + "/legal"
    attempts = [(r, send(b, r)) for r in (root, other)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda t: confirm(b, *t), attempts))
    assert len(calls) == 1 and sum(r["held"] for r in results) == 50


def test_response(env, allowed, monkeypatch):
    b, root, calls = env
    p = send(b, root)

    def respond(*args):
        calls.append(args)
        return {
            **proof(p),
            "items": [{"kind": "law", "title": "合成规范", "effective": "2021-01-01"}],
        }

    monkeypatch.setattr(pkulaw, "invoke", respond)
    received = confirm(b, root, p)
    assert received["state"] == "成功" and "不在" in received["items"][0]["review"]
    assert not confirm(b, root, p)["items"]
    assert len(calls) == 1


def test_handover(env, allowed, monkeypatch, accounts, runtime):
    b, root, calls = env
    case = root[:-6]
    successor = accounts["successor"]
    p = send(b, root)

    def respond(*args):
        calls.append(args)
        post(
            b,
            case + "/handover",
            {
                "new_lead_id": data(successor.session())["membership_id"],
                "reason": "模拟交接",
            },
            info(b, case)["revision"],
            "handover",
        )
        return proof(p)

    monkeypatch.setattr(pkulaw, "invoke", respond)
    r = b.client.post(
        root + "/confirm",
        headers=headers(b),
        json=dict(B, preview_id=p["id"], confirmed=True),
    )
    assert r.status_code in (403, 404)
    assert len(calls) == 1
    assert not info(successor, root + "/status")["receipts"]
    with runtime.db.connect() as db:
        assert (
            db.scalar(
                text("SELECT spent FROM legal_request WHERE id=:r"), {"r": p["id"]}
            )
            == 35
        )


@pytest.mark.parametrize("kind", ["law", "case"])
def test_binding_and_balance(env, monkeypatch, tmp_path, runtime, kind):
    from scripts.bind_pkulaw import configure

    b, root, calls = env
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    monkeypatch.setenv("CASEAXIS_LEGAL_MCP", "enabled")
    token = "mock-" + uuid4().hex
    assert configure(runtime, b.key, b.password, token)
    (encrypted,) = (tmp_path / ".local" / "pkulaw").glob("*.bin")
    assert token.encode() not in encrypted.read_bytes()
    st = info(b, root + "/status")
    assert st["configured"] and token not in str(st)
    body = B | {"kind": kind}
    p = send(b, root, payload=body)
    assert p["state"] == "积分受阻" and not p["can_send"]
    assert token not in str(p) and not calls
    key = uuid4()
    assert send(b, root, "balance", {}, key)["total"] == 16000
    send(b, root, "balance", {}, key)
    result = confirm(b, root, p, body)
    assert result["state"] == "积分受阻" and result["spent"] is None
    assert len(calls) == 1
    assert configure(runtime, b.key, b.password, None)
    assert not info(b, root + "/status")["configured"]
    assert not encrypted.exists()


@pytest.mark.parametrize(
    "value", ["", "Bearer ", "YOUR_ACCESS_TOKEN", "bad input", '{"token":"x"}']
)
def test_bad_binding_format(value):
    from scripts.bind_pkulaw import normalize_token

    with pytest.raises(ValueError):
        normalize_token(value)


def test_personal_balance_cli(env, monkeypatch, tmp_path, runtime, capsys):
    import sys
    from types import SimpleNamespace

    from scripts import bind_pkulaw as cli

    b, _, calls = env
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "Runtime", lambda name: runtime)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, "argv", ["bind_pkulaw", "--login", b.key, "--permit"])
    supplied = iter([b.password, "", "Bearer synthetic-test-value"])
    monkeypatch.setattr(cli, "getpass", lambda prompt: next(supplied))
    cli.main()
    assert not calls
    monkeypatch.setattr(sys, "argv", ["bind_pkulaw", "--login", b.key, "--balance"])
    monkeypatch.setattr(cli, "getpass", lambda prompt: b.password)
    cli.main()
    assert calls == [("synthetic-test-value",)]
    output = capsys.readouterr().out
    assert "16,000" in output and "synthetic-test-value" not in output
    monkeypatch.setattr(sys, "argv", ["bind_pkulaw", "--login", b.key, "--prices"])

    def rates(token):
        calls.append("prices")
        return {"law": {"enabled": True, "points": 17}}

    monkeypatch.setattr(pkulaw, "entitlements", rates)
    cli.main()
    result = capsys.readouterr().out
    assert (
        "17 分/次" in result
        and "未核实" in result
        and "synthetic-test-value" not in result
    )
    assert calls[-1] == "prices" and len(calls) == 2


def test_prices_are_not_quotes(env, monkeypatch):
    b, root, calls = env

    def rates(token):
        calls.append("prices")
        return {"law": {"enabled": True, "points": 17}}

    monkeypatch.setattr(pkulaw, "entitlements", rates)
    assert send(b, root, "prices", {})["rates"] == {} and not calls
    monkeypatch.setattr(policy, "binding", lambda op: policy.Binding("id", "synthetic"))
    key = uuid4()
    assert send(b, root, "prices", {}, key)["rates"]["law"]["points"] == 17
    assert send(b, root, "prices", {}, key)["rates"] == {}
    send(b, root, "prices", {"topic": "extra"}, expected=400)
    assert not send(b, root)["can_send"] and calls == ["prices"]


@pytest.mark.parametrize(
    "status,body,reason",
    [
        ("denied", None, "授权"),
        ("limited", None, "受限"),
        ("success", {"items": []}, "空列表"),
        ("success", {"unknown": "sensitive"}, "格式"),
        ("success", {"items": [{"server_id": "unknown"}]}, "未找到"),
        (
            "success",
            {"items": [{"server_id": "mcp-law", "points_per_call": True}]},
            "字段",
        ),
        ("timeout", None, "超时"),
    ],
)
def test_price_diagnostics(env, monkeypatch, status, body, reason):
    b, root, calls = env
    monkeypatch.setattr(policy, "binding", lambda op: policy.Binding("id", "synthetic"))

    def response(token, tool, args):
        calls.append((tool, args))
        if status == "timeout":
            raise TimeoutError("sensitive")
        return status, body

    monkeypatch.setattr(pkulaw, "_call", response)
    result = send(b, root, "prices", {})
    assert not result["rates"] and reason in result["reason"]
    assert "sensitive" not in str(result) and "synthetic" not in str(result)
    assert calls == [("list_entitlements", {})]


def test_send_gate(env, allowed, monkeypatch, runtime):
    b, root, calls = env
    p = send(b, root)
    checks = iter((allowed, None))
    monkeypatch.setattr(policy, "verified_quote", lambda *a: next(checks))
    outcome = confirm(b, root, p)
    assert outcome["held"] == 0 and outcome["state"] == "已取消"
    assert not calls


def test_timeout(env, allowed, monkeypatch):
    b, root, calls = env

    def timeout(*args):
        calls.append(args)
        raise TimeoutError()

    monkeypatch.setattr(pkulaw, "invoke", timeout)
    p = send(b, root)
    assert confirm(b, root, p)["state"] == "待对账"
    assert confirm(b, root, p)["held"] == 50
    assert len(calls) == 1


def test_session_and_expiry(env, allowed, monkeypatch):
    from caseaxis import legal

    from tests.support import Browser

    b, root, calls = env
    other = Browser(b.rt, {b.key: b.password}, b.key).sign_in()
    p = send(b, root)
    assert confirm(other, root, p)["state"] == "已失效"
    p = send(b, root)

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(minutes=6)

    monkeypatch.setattr(legal, "datetime", Future)
    assert info(b, root + "/receipts/" + p["id"])["state"] == "已失效"
    assert info(b, root + "/status")["receipts"][0]["state"] == "已失效"
    assert confirm(b, root, p)["state"] == "已失效"
    assert not calls
