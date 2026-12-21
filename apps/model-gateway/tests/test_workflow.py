"""只使用内存样本和本地模拟回执测试边界，正常回归不能访问外网。"""

import json
import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

import workflow_eval as ev
from gateway import providers
from gateway import semantic as sem
from gateway.policy import FLASH, Refused
from gateway.workflow_samples import SAMPLES
from workflow_score import compare, rules_only


def part(quote="我将还款。", **kw):
    return {
        "id": 1,
        "type": "付款承诺",
        "quote": quote,
        "subject": "我",
        "time": "",
        "amount": "",
        "action": "还款",
    } | kw


def response(values):
    return {
        "model": FLASH,
        "choices": [
            {
                "message": {"role": "assistant", "content": json.dumps({"items": values})},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 512, "completion_tokens": 100, "prompt_cache_hit_tokens": 128},
    }


def ledger():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE calls (slot INTEGER UNIQUE, held INTEGER, paid INTEGER, receipt TEXT)")
    db.executemany(
        "INSERT INTO calls VALUES(?,1000,1000,?)", [(i, '{"cost":"0.001000"}') for i in range(7)]
    )
    db.commit()
    return db


@pytest.fixture
def no_network(monkeypatch):
    monkeypatch.setattr(sem.providers, "resolve", lambda *a: pytest.fail("不能读取凭据"))
    monkeypatch.setattr(sem.transport, "request", lambda *a, **k: pytest.fail("不能真实发送"))


def test_corpus(no_network, monkeypatch):
    ev.run()
    group = ev.groups()[0]
    body = json.loads(sem.prepare(group))
    assert body["model"] == FLASH and body["max_tokens"] == 2048 and "tools" not in body
    assert json.loads(body["messages"][1]["content"]) == [
        {"id": i, "text": v} for i, v in enumerate(group, 1)
    ]
    assert sum(sem.upper(sem.prepare(g)) for g in ev.groups()) < Decimal("0.2")
    monkeypatch.setattr(ev, "SAMPLES", SAMPLES[:-1] + (("未获准的其他内容", "证据不足"),))
    with pytest.raises(Refused, match="UNREGISTERED_CORPUS"):
        ev.run(True)


@pytest.mark.parametrize("lines", [None, "a", [], [""], ["   "], [None], ["a"] * 11, ["中" * 6000]])
def test_invalid_input(no_network, lines):
    with pytest.raises(Refused):
        sem.analyze(lines, Decimal(1))


def test_budget_and_price(no_network):
    with pytest.raises(Refused, match="BUDGET"):
        sem.analyze(["文字"], Decimal(0))
    peak = datetime(2026, 12, 21, 11, 59, tzinfo=sem.CST)
    assert sem.tariff(peak) == sem.PEAK and sem.tariff(peak + timedelta(minutes=1)) == sem.OFF
    with pytest.raises(Refused, match="STALE_PRICE"):
        sem.tariff(peak + timedelta(days=1))
    db = ledger()
    with pytest.raises(Refused, match="BUDGET"):
        ev.reserve(db, 7, Decimal("1.993001"))
    assert ev.reserve(db, 7, Decimal("1.993000"))
    with pytest.raises(Refused, match="PENDING"):
        ev.reserve(db, 8, Decimal("0.001000"))
    db.close()


def test_replay_and_unknown(no_network, monkeypatch):
    db = ledger()
    count = 0

    def call(lines, cap):
        nonlocal count
        count += 1
        assert lines == ev.groups()[count - 1]
        if count == 2:
            raise TimeoutError()
        return {"items": [], "cost": "0.001000", "rejected": []}

    monkeypatch.setattr(sem, "analyze", call)
    ev.measure(db, 7)
    ev.measure(db, 7)
    assert count == 1
    with pytest.raises(TimeoutError):
        ev.measure(db, 8)
    with pytest.raises(Refused, match="PENDING"):
        ev.measure(db, 8)
    with pytest.raises(Refused, match="PENDING"):
        ev.measure(db, 9)
    assert (
        count == 2
        and db.execute("SELECT COUNT(*) FROM calls WHERE paid IS NULL").fetchone()[0] == 1
    )
    db.close()


@pytest.mark.parametrize("key", ["id", "type", "quote", "subject", "time", "amount", "action"])
def test_missing_fields(key):
    v = part()
    del v[key]
    assert sem.validate(response([v]), ["我将还款。"]) == []


@pytest.mark.parametrize(
    "values,code",
    [
        ([], "MISSING_ID"),
        ([part(), part()], "DUPLICATE_ID"),
        ([part(id=True)], "INVALID_ID"),
        ([part(id=3)], "INVALID_ID"),
        ([part(amount="50万元")], "INVALID_AMOUNT"),
        ([part(quote="我不会还款。")], "QUOTE_MISMATCH"),
        ([part(type="履行")], "INVALID_TYPE"),
        ([part(subject="张某")], "INVALID_SUBJECT"),
        ([part(time="明天")], "INVALID_TIME"),
        ([part(action="付款")], "INVALID_ACTION"),
        ([part(notes="多余")], "INVALID_FIELDS"),
    ],
)
def test_invalid_references(values, code):
    valid, reasons = sem._validated(response(values), ["我将还款。"])
    assert valid == [] and reasons[0]["reason"] == code


def test_invalid_response():
    sample = ["我将还款。"]
    payload = response([part()])
    assert sem.validate(payload, sample)[0]["type"] == "付款承诺"
    bad = payload["choices"][0]["message"]
    bad["tool_calls"] = [{}]
    assert not sem.validate(payload, sample)
    del bad["tool_calls"]
    for raw in ("", "[]", "{}", '{"items":[],"items":[]}', '{"items": null}', "invalid"):
        bad["content"] = raw
        assert not sem.validate(payload, sample)
    assert not sem.validate(response([part()]) | {"model": "other"}, sample)


@pytest.mark.parametrize(
    "quote", ["我下个月一定给你补上。", "我还没有付款。", "验收了我再付。", "他告诉我已经付了。"]
)
def test_no_paid_guess(quote):
    x = part(quote, type="已付陈述", subject="", action="")
    assert sem._validated(response([x]), [quote]) == ([], [{"id": 1, "reason": "CHECK_PAYMENT"}])


def test_multi_value():
    text = SAMPLES[6][0]
    assert sem.mentioned_amounts(text) == ["五十万", "十万", "四十万"]
    assert sem.mentioned_amounts("欠款 500,000.50元，尚欠50万元。") == ["500,000.50元", "50万元"]
    for value in ("五十万、十万、四十万", "40万元", "四十", "五十万，已还十万"):
        item = part(text, type="余额陈述", subject="", amount=value, action="剩下")
        assert sem._validated(response([item]), [text]) == (
            [],
            [{"id": 1, "reason": "INVALID_AMOUNT"}],
        )
    assert sem.validate(response([item | {"amount": "四十万"}]), [text])[0]["amount"] == "四十万"
    assert not sem.validate(
        response([part("我将还款150万元。", amount="50万元")]), ["我将还款150万元。"]
    )


def test_usage_survives_rejection(monkeypatch, no_network):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 21, 10, 0, tzinfo=tz)

    monkeypatch.setattr(sem, "datetime", Clock)
    monkeypatch.setattr(
        sem.providers,
        "resolve",
        lambda cap: (providers.Config(providers.BASES["DEEPSEEK"][0], "fixture"), []),
    )
    raw = response([part(amount="无依据")])
    monkeypatch.setattr(sem.transport, "request", lambda *a, **kw: raw)
    receipt = sem.analyze(["我将还款。"], Decimal(1))
    assert receipt["items"] == []
    assert receipt["rejected"] == [{"id": 1, "reason": "INVALID_AMOUNT"}]
    assert "无依据" not in str(receipt) and "fixture" not in str(receipt)
    assert receipt["cost"] == "0.001574"
    raw["usage"]["prompt_cache_hit_tokens"] = 513
    with pytest.raises(Refused, match="INVALID_USAGE"):
        sem.analyze(["我将还款。"], Decimal(1))


def test_baseline_and_fixed_denominator(no_network):
    corpus = ev.groups()
    rules = rules_only(corpus)
    assert len(rules) == 30 and any(v["kind"] == "AMOUNT" for v in rules[17])
    report = compare(
        corpus,
        rules,
        {
            0: {
                "model": FLASH,
                "items": [
                    {
                        "id": 1,
                        "type": "已付陈述",
                        "subject": "",
                        "amount": "",
                        "time": "",
                        "action": "",
                    }
                ],
                "cost": "0.001",
                "usage": {},
            }
        },
    )
    assert report["未命中"] == 30 and report["错分"] == 1 and report["未覆盖"] == 29
    assert report["承诺或有条件误作已付"] == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("借了五十万，已还十万，剩下四十万。", ["五十万", "十万", "四十万"]),
        ("甲借款20万，另借20万。", ["20万", "20万"]),
        ("有三万人可参加，数量约五万件。", []),
        ("客户承诺付款2.34万元。", ["2.34万元"]),
        ("一亿人，路程十万公里。", []),
        ("借款人还了五万件货。", []),
    ],
)
def test_mentioned_amounts(text, expected):
    assert sem.mentioned_amounts(text) == expected


def test_combined_amounts(no_network):
    # 用生产校验入口而非直接拼造 amounts 验证多值字段。未获准项不应成为本地推断的跳板。
    corpus = ev.groups()
    rules = rules_only(corpus)
    multi = part(SAMPLES[6][0], type="余额陈述", subject="", amount="四十万", action="剩下", id=2)
    candidate = sem.validate(response([multi]), corpus[1])[0]
    assert candidate["amount"] == "四十万"
    assert candidate["amounts"] == ["五十万", "十万", "四十万"]
    assert "quote" not in candidate
    receipts = {1: {"model": FLASH, "cost": "0.00", "usage": {}, "items": [candidate]}}
    fields = compare(corpus, rules, receipts)["字段观察"]["amount"]
    assert fields["规则"]["hits"] == 2
    assert fields["规则加模型"]["hits"] == 3
    assert fields["本地补足后"]["hits"] == 5
    assert fields["本地补足后"]["missing"] == [27]


def test_no_false_paid_in_fixed_labels():
    # 只在本地把类别故意改错，确认客户端能拒绝转述、条件或余额片段中的“付款”。
    for text, kind in SAMPLES:
        claimed = part(text, type="已付陈述", subject="", action="")
        assert bool(sem.validate(response([claimed]), [text])) == (kind == "已付陈述")


def test_no_filled_amount_for_missing_entries():
    lines = ["以前说过要还款。", "还剩一万元。"]
    good = part(lines[1], id=2, type="余额陈述", subject="", action="还剩", amount="一万元")
    values, rejected = sem._validated(response([good]), lines)
    assert rejected == [{"id": 1, "reason": "MISSING_ID"}]
    assert len(values) == 1 and values[0]["id"] == 2 and values[0]["amounts"] == ["一万元"]
    bad = part(lines[0], id=1, subject="", action="", amount="一万元")
    assert sem._validated(response([bad, good]), lines)[1] == [
        {"id": 1, "reason": "INVALID_AMOUNT"}
    ]
