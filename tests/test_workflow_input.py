"""仅验证本地选择、引用和脱敏。无任何云端请求。"""

from types import SimpleNamespace

import pytest
from caseaxis import semantic_input as inputs
from caseaxis import semantic_policy as policy
from caseaxis.passages import passages

from tests.test_workflow import unit


@pytest.mark.parametrize(
    "value",
    [
        "联系 138 8888 8888",
        "银行卡号 12345",
        "邮件 a@b.test",
        "来自 https://example.com/a",
        "家庭地址不方便透露",
        "身份证号已核对",
        "病历编号未核对",
        "见 file:///x",
        "请用 123456789012345678 查看",
    ],
)
def test_no_sensitive(value):
    assert inputs.mask(value, {}) is None


def test_prepare_context():
    texts = [
        "甲方：张某，尚未支付货款。",
        "原告在等尾款。",
        "文件识别结果。",
        "定于下周归还。",
        "不公开。",
    ]
    us = [unit(n, t, {"type": "text", "line": n}) for n, t in enumerate(texts, 1)]
    for u, level in zip(us, ["L1", "L3", "L2", "L1", None], strict=True):
        u["quality"]["sensitivity"] = level
        u["candidates"] = []
        u["review"]["history"] = []
    us[0]["candidates"] = [{"kind": "PERSON", "value": "张某"}]
    result = inputs.collect({"units": us, "passages": passages(us, [])})
    assert len(result) == 2 and "张某" not in str(result) and "主体" in str(result)
    assert [e["ids"] for e in result] == [["1"], ["4"]]
    assert [j["digest"] for j in inputs.plan(result, {})] == [
        j["digest"] for j in inputs.plan(result, {})
    ]
    assert not any(t in str(result) for t in texts[1:3] + texts[4:])


def test_partition():
    rows = [
        {"text": f"第{i}段", "ids": [str(i)], "versions": [str(i)]} for i in range(11)
    ]
    before = list(inputs.plan(rows, {1: 10}))
    assert len(before) == 3 and "第10段" in before[0]["lines"]
    assert [n for x in before for n in x["positions"].values()] == [
        r["ids"] for r in rows
    ]
    rows[0]["text"] = "更正"
    after = list(inputs.plan(rows, {1: 10}))
    assert before[0]["digest"] != after[0]["digest"]
    assert before[1:] == after[1:]


def test_offline(monkeypatch):
    def unavailable(*a):
        raise OSError()

    monkeypatch.setattr(inputs, "gateway", unavailable)
    assert inputs.related(["合同", "原文"]) == ({}, None)


def test_no_outbound_without_permission(monkeypatch):
    from caseaxis.protocol import Problem

    for levels in ([], ["L1"], ["L1", None], ["L1", "L2"], ["L3", "L1"]):
        with pytest.raises(Problem):
            policy.packet(["测试"], levels, True)
    with pytest.raises(Problem):
        policy.packet(["测试"], ["L1", "L1"], False)
    for cost in ["0", "-10", "12.123", "NaN", "5e400", "0.0", 3, False]:
        with pytest.raises(Problem):
            policy.ceiling(cost)
    policy.review(
        {"case_limit": "10.00", "item_limit": "1", "enabled": True, "level": "L1"}
    )
    with pytest.raises(Problem):
        policy.review(
            {"case_limit": "10", "item_limit": "1", "enabled": True, "level": "L3"}
        )
    if not inputs.EXE.is_file():
        pytest.skip("本机无模型网关")
    valid = policy.packet(["我还没给你。"], ["L1", "L1"], True, 1)
    response = inputs.gateway("workflow_semantics.py", valid, 15)
    assert response == {"refused": "LOCAL_ONLY"}


def test_validate_on_return():
    from caseaxis.semantic_policy import MODEL, PROMPT, suggestions

    original = {"lines": ["我付了100元。", "我没有收到。"], "positions": {1: ["a"]}}
    valid = {
        "id": 1,
        "type": "已付陈述",
        "subject": "我",
        "action": "付了",
        "amount": "100元",
        "time": "",
        "amounts": ["100元"],
    }
    response = {
        "model": MODEL,
        "prompt": PROMPT,
        "items": [valid, {"id": 2, "type": "否认收款"}],
    }
    assert [x["ids"] for x in suggestions(response, original)] == [["a"]]
    for bad in (
        {"amounts": ["999元"]},
        {"subject": "张三"},
        {"id": 2},
        {"id": 3},
        {"time": "昨天"},
        {"id": True},
        {"type": "已核实履行"},
        {"type": {"label": "付款承诺"}},
        {"action": False},
        {"action": "我没有收到。"},
        {"extra": 1},
        {"amount": "00元", "amounts": ["00元"]},
        {"amounts": ["100元", "100元"]},
        {"amounts": []},
    ):
        assert not suggestions(dict(response, items=[dict(valid, **bad)]), original)
    assert not suggestions(dict(response, items=[valid, valid]), original)
    assert not suggestions(dict(response, prompt="old"), original)
    for items in [None, True, {}, [None, "x"], [{"id": 1, "type": "已付陈述"}]]:
        assert not suggestions(dict(response, items=items), original)
    for key in valid:
        row = valid.copy()
        row.pop(key)
        assert not suggestions(dict(response, items=[row]), original)


@pytest.fixture
def entry(monkeypatch):
    """只运行本地网关校验，替换供应商函数，禁止加载凭据或联网。"""
    monkeypatch.syspath_prepend(str(inputs.GATEWAY))
    import workflow_semantics

    def no_cloud(*args, **kwargs):
        pytest.fail("离线测试不得进入供应商调用")

    monkeypatch.setattr(workflow_semantics.semantic, "config", no_cloud)
    monkeypatch.setattr(workflow_semantics.semantic, "analyze", no_cloud)
    monkeypatch.delenv("CASEAXIS_EVIDENCE_CLOUD", raising=False)
    return workflow_semantics


def _view(*sentences):
    rows = [
        unit(i, text, {"type": "text", "line": i}, sensitivity="L1")
        for i, text in enumerate(sentences, 1)
    ]
    for row in rows:
        row["candidates"] = []
        row["review"]["history"] = []
    return {"units": rows, "passages": passages(rows, [])}


@pytest.mark.parametrize(
    "text",
    [
        "张三让我把钱交给李四。",
        "张 三：我付了100元。",
        "王小红说会还钱。",
        "广州天河区。",
        "上海南京路1号。",
        "住在人民路。",
        "东楼三单元。",
        "130-1234-5678",
        "０１０－１２３４５６７８",
        "一三八、八八八八、八八八八",
        "130.1234.5678",
        "123\u200b456789",
        "我在北京。",
        "我还款给Alice。",
        "交易编号123456",
        "我已经付款。请看附件。",
        "请转到123456",
        "我付了100元，139 0000 0000。",
    ],
)
def test_uncertain_identity_stays_local(entry, text):
    assert inputs.mask(text, {}) is None
    job = policy.packet(["我没有收到。", text], ["L1"] * 3, True, 1)
    with pytest.raises(entry.Refused, match="PRIVATE"):
        entry.check(job)


def test_late_names_and_gap(entry):
    view = _view(
        "周然说我付了500元。",
        "不公开。",
        "周然说已还款。",
        "发件人：王浩。",
        "王浩说未付款。",
    )
    view["units"][1]["quality"]["sensitivity"] = "L3"
    view["units"][2]["quality"]["sender"] = "周然"
    rows = inputs.collect(view)
    assert [r["ids"] for r in rows] == [["1"], ["3"], ["4"], ["5"]]
    assert all("周然" not in r["text"] and "王浩" not in r["text"] for r in rows)
    assert rows[0]["text"].startswith("〔主体1〕") and rows[1]["text"].startswith(
        "〔主体1〕"
    )
    assert rows[-1]["text"].startswith("〔主体2〕")
    plans = list(inputs.plan(rows, {0: 1, 1: 0}))
    assert len(plans) == 2 and plans[0]["lines"] == [rows[0]["text"]]
    for part in plans:
        assert (
            entry.check(
                policy.packet(part["lines"], ["L1"] * (len(part["lines"]) + 1), True)
            )
            > 0
        )


def test_accepted_must_match_original_and_version():
    view = _view("我还没给你。")
    review = view["units"][0]["review"]
    history = {"action": "ACCEPT", "text": "", "unit_id": "v2"}
    review.update(status="ACCEPT", history=[history])
    view["passages"] = passages(view["units"], [])
    assert inputs.collect(view)[0]["versions"] == ["v2"]
    for text in ["我给你了。", "张三说已还。", None]:
        history["text"] = text
        assert not inputs.collect(view)
    history.update(text="", unit_id="v3")
    assert not inputs.collect(view)


def test_closed_when_dictionary_absent(entry, monkeypatch, tmp_path):
    monkeypatch.setattr(inputs, "GATEWAY", tmp_path)
    monkeypatch.setattr(entry, "__file__", str(tmp_path / "workflow_semantics.py"))
    for module in (inputs, entry):
        monkeypatch.setattr(module, "TOKEN", module._tokens())
    assert inputs.mask("我还没给你。", {}) is None
    with pytest.raises(entry.Refused, match="PRIVATE"):
        entry.check(policy.packet(["我还没给你。"], ["L1"] * 2, True))


def test_business_and_gateway_accept_frozen_examples_offline(entry):
    from gateway.workflow_samples import SAMPLES

    for text, _label in SAMPLES:
        assert inputs.mask(text, {}) == text
        assert entry.check(policy.packet([text], ["L1"] * 2, True)) > 0


def test_hybrid_only_for_exact_command_and_scope(monkeypatch):
    key = "CASEAXIS_EVIDENCE_CLOUD"
    envs = []

    def run(_args, **kwargs):
        envs.append(kwargs["env"].get(key))
        assert "SYNTHETIC_MARKER" not in kwargs["env"]
        return SimpleNamespace(returncode=0, stdout=b"{}")

    monkeypatch.setattr(inputs.subprocess, "run", run)
    monkeypatch.setenv("SYNTHETIC_MARKER", "unrelated")
    monkeypatch.setenv(key, "hybrid-l1")
    job = policy.packet(["我未付款。"], ["L1"] * 2, True, 1)
    command = "workflow_semantics.py"
    inputs.gateway(command, job, 1)
    inputs.gateway("workflow_context.py", job, 1, allow_hybrid=True)
    inputs.gateway(command, dict(job, mode="estimate"), 1, allow_hybrid=True)
    inputs.gateway(command, dict(job, authorized=False), 1, allow_hybrid=True)
    inputs.gateway(command, dict(job, levels=["L1", "L3"]), 1, allow_hybrid=True)
    inputs.gateway(command, dict(job, lines=["张三说明天付款。"]), 1, allow_hybrid=True)
    inputs.gateway(command, job, 1, allow_hybrid=1)
    inputs.gateway(command, job, 1, allow_hybrid=True)
    monkeypatch.delenv(key)
    inputs.gateway(command, job, 1, allow_hybrid=True)
    with pytest.raises(ValueError, match="BAD_SCOPE"):
        inputs.gateway("other.py", job, 1, allow_hybrid=True)
    assert envs == [None] * 7 + ["hybrid-l1", None]


def test_offline_gate_receipt(entry, monkeypatch):
    job = policy.packet(["借了五十万，已还十万，剩下四十万。"], ["L1"] * 2, True, 1)
    reserved = entry.check(job)
    job["reserved"] = str(reserved)
    with pytest.raises(entry.Refused, match="LOCAL_ONLY"):
        entry.execute(job)
    monkeypatch.setenv("CASEAXIS_EVIDENCE_CLOUD", "hybrid-l1")
    for value in ["0", "NaN", "1", True, None, []]:
        with pytest.raises(entry.Refused, match="BUDGET"):
            entry.execute(dict(job, reserved=value))
    with pytest.raises(entry.Refused, match="BAD_SCOPE"):
        entry.execute(dict(job, levels=["L1", "L2"]))

    def receipt(lines, amount):
        assert amount == reserved
        item = entry.semantic.local_fields(
            {
                "id": 1,
                "type": "余额陈述",
                "subject": "",
                "time": "",
                "action": "剩下",
                "amount": "四十万",
            },
            lines[0],
        )
        return {
            "model": entry.semantic.FLASH,
            "prompt": entry.semantic.PROMPT_VERSION,
            "items": [item],
        }

    monkeypatch.setattr(entry.semantic, "analyze", receipt)
    part = {"lines": job["lines"], "positions": {1: ["a"]}}
    result = policy.suggestions(entry.execute(job), part)
    assert (
        result[0]["amounts"] == ["五十万", "十万", "四十万"]
        and result[0]["amount"] == "四十万"
    )


def test_context_only_indexes(entry, monkeypatch):
    import workflow_context

    def embed(texts):
        return {
            "vectors": [[1, 0], [1, 0], [0, 1]],
            "segments": [{"source": i} for i in range(len(texts))],
            "version": "bge-m3/offline",
            "usage": {"cloud_cost": 0},
        }

    monkeypatch.setattr(
        workflow_context, "get_engine", lambda: SimpleNamespace(embed=embed)
    )
    result = workflow_context.related(["我已付款。", "还了。", "未收到。"])
    assert result == {
        "links": [[0, 1], [1, 0]],
        "version": "bge-m3/offline",
        "usage": {"cloud_cost": 0},
    }
    result["links"].extend([[0, 10], [True, 2], [2, 0.0]])
    monkeypatch.setattr(inputs, "gateway", lambda *args: result)
    assert inputs.related(["甲", "乙", "丙"]) == ({0: 1, 1: 0}, "bge-m3/offline")


def test_keep_payment_verb_even_when_parser_mistakes_for_name():
    view = _view("甲方已付货款。", "乙方尚未付款。")
    for u in view["units"]:
        u["candidates"] = [{"kind": "PERSON", "value": u["text"][2:-1]}]
    assert [s["text"] for s in inputs.collect(view)] == [
        "甲方已付货款。",
        "乙方尚未付款。",
    ]


def test_hidden_unclassified_and_stale_sources():
    for flag in ("blocked", "hidden", "ACCOUNT", "REFERENCE", "IDENTITY"):
        view = _view("我付了100元。")
        if flag == "blocked":
            view["passages"][0]["parts"][0]["blocked"] = True
        elif flag == "hidden":
            view["units"][0]["quality"]["hidden"] = True
        else:
            view["units"][0]["candidates"] = [{"kind": flag, "value": "100"}]
        assert not inputs.collect(view)
