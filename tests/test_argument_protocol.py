"""V0.8 简化协议。只允许确定性的结构整理，不修改意见或旧的审核依据。"""

import json
from copy import deepcopy
from decimal import Decimal

import pytest
from caseaxis import argument_protocol as protocol
from caseaxis import argument_roles as roles

from tests.test_argument_roles import context, reply


def packet():
    ctx = context()
    ctx["sources"][2]["text"] = "记载64万元。未核实交付！签名待核。"
    return reply(ctx, "preread", [])[0]


def note(refs, text="需回查原件"):
    return {
        "records": [{"text": text, "gap": "登记信息待核", "refs": refs}],
        "uncovered": [],
    }


def test_bound_sentence_and_repairs():
    original = packet()
    system, wire = protocol.request(original)
    assert not {"step_id", "snapshot_digest", "skill_version"} & wire.keys()
    assert "记载64万元" not in system
    schema = json.loads(system.split("JSON Schema。")[-1])
    props = schema["properties"]["records"]["items"]["properties"]
    assert set(props) == {"refs", "text", "gap"}
    assert props["refs"]["items"]["enum"] == [
        "F01",
        "E01.1",
        "E01.2",
        "E01.3",
        "E02",
        "L01",
    ]
    assert schema["properties"]["uncovered"]["items"]["enum"] == [
        "M01",
        "F01",
        "E01",
        "E02",
        "L01",
    ]
    assert list(wire["sources"][1]["sentences"]) == ["E01.1", "E01.2", "E01.3"]
    assert wire["differences"] == [
        {
            "refs": ["E01", "E02"],
            "sentence_refs": ["E01.1", "E02"],
            "element": "M01",
            "difference_yuan": "70000.00",
            "status": "pending_verification",
        }
    ]
    data = note([{"alias": "E01.1"}, "E01.1", "E01.2", "E02"], "差额7万元待核。")
    body = "```json\n" + json.dumps(data) + "\n```"
    out, fixes = protocol.decode(original, body)
    assert fixes == ("FENCE", "REF_ALIAS", "REF_DEDUP")
    first = out["records"][0]
    assert first["text"] == data["records"][0]["text"]
    assert first["key"] == "I01" and first["kind"] == "precheck"
    assert first["refs"][0] == {
        "alias": "E01",
        "use": "evidence",
        "version": "v1",
        "start": 0,
        "end": len("记载64万元。未核实交付！"),
        "quote": "记载64万元。未核实交付！",
    }
    assert roles.validate(original, out) == out
    changed = deepcopy(original)
    changed["context"]["sources"][2]["version"] = "v2"
    with pytest.raises(ValueError):
        roles.validate(changed, out)
    changed["skill_version"] = "C20.preread.2"
    with pytest.raises(protocol.ProtocolError, match="OUTPUT_BINDING"):
        protocol.decode(changed, body)


def test_scalar_reference_and_prior_reconstruction():
    p = packet()
    data = note(["E01.1", "E02"], "差额7万元待核。")
    data["records"].extend(note("E01.2")["records"])
    out, fixes = protocol.decode(p, json.dumps(data))
    assert fixes == ("REF_LIST",)
    r = out["records"][1]["refs"][0]
    assert r["quote"] == "未核实交付！" and r["start"] == len("记载64万元。")
    ctx = p["context"]
    row = {
        "text": "记载尚待核对。",
        "element": "M01",
        "alternative": "交易关系不明",
        "condition": "核实交付",
        "gap": "材料待查",
        "refs": ["F01", "E01.1", "E01.2", "E02", "L01"],
    }
    draft, _ = protocol.decode(
        reply(ctx, "draft", [])[0], json.dumps({"records": [row], "uncovered": []})
    )
    ctx["parts"] = draft["records"]
    _, wire = protocol.request(reply(ctx, "challenge", [])[0])
    assert wire["parts"][0]["refs"] == row["refs"]
    assert "version" not in wire["sources"][0]


@pytest.mark.parametrize(
    "bad",
    [
        "前言{}",
        "```json\n```json\n{}\n```\n```",
        "{}{}",
        '{"records":[],"records":[],"uncovered":[]}',
        '{"records":[NaN],"uncovered":[]}',
        '{"records":[],"uncovered":[],"covered":[]}',
        '{"records":[]}',
        json.dumps(note(["L01"]) | {"step_id": "untrusted"}),
        json.dumps(note(["L01"], "测试\u0000非法内容")),
    ],
)
def test_no_freeform_or_duplicate_keys(bad):
    with pytest.raises(protocol.ProtocolError, match="OUTPUT_FORMAT"):
        protocol.decode(packet(), bad)


@pytest.mark.parametrize(
    ("refs", "reason"),
    [
        (["E01"], "REF_AMBIGUOUS"),
        (["E01.1", "E01.3"], "REF_AMBIGUOUS"),
        (["E01.2", "E01.1"], "REF_AMBIGUOUS"),
        (["E01.4"], "REF_UNKNOWN"),
        ([{"alias": "E01.1", "quote": "伪造"}], "REF_STRING_REQUIRED"),
        (["M01"], "REF_ELEMENT"),
    ],
)
def test_ref_boundary(refs, reason):
    with pytest.raises(protocol.ProtocolError, match=reason) as e:
        protocol.decode(packet(), json.dumps(note(refs)))
    assert e.value.index == 0 and e.value.field == "refs"


@pytest.mark.parametrize("key", ["origin", "key", "kind", "burden", "可疑的隐私字段"])
def test_no_technical_or_unknown_fields(key):
    data = note(["F01"])
    data["records"][0][key] = "隐私数据"
    with pytest.raises(protocol.ProtocolError) as e:
        protocol.decode(packet(), json.dumps(data))
    assert "隐私" not in str(e.value) + e.value.field + e.value.reason()


def test_review_does_not_mutate_or_auto_correct():
    p = packet()
    data = note(["E01.1"], "E01.2的记载需核对。")
    with pytest.raises(protocol.ProtocolError, match="REVIEW_LINK") as e:
        protocol.decode(p, json.dumps(data))
    assert "待主办复核" in e.value.reason()
    with pytest.raises(protocol.ProtocolError, match="OUTPUT_COVERAGE"):
        protocol.decode(p, json.dumps(note(["F01"]) | {"uncovered": ["F01"]}))
    assert p["context"]["parts"] == []


@pytest.mark.parametrize(
    "gap",
    [
        "尚需核实7万元的交付凭证。",
        "向请求方调取完整银行流水或收据，核实64万元借款的实际交付方式与对应交易，向模拟乙核实收款记录。",
        "请进一步核对570,000元款项的实际支付时间及对应的流水。",
        "需调取70,000.00元的银行流水。",
        "缺少7万元的付款记录。",
        "缺少7万元差额部分的交付凭证。",
        "缺少7万元差额（待核）对应的支付凭证。",
        "差额7万元。",
        "7万元的差额。",
        "缺少相应的交付凭证，建议向经办人核对。",
    ],
)
def test_server_owns_difference_and_preserves_gap(gap):
    original = packet()
    system, wire = protocol.request(original)
    assert "不必重复金额和待核标签" in system
    assert original["skill_version"] == "C20.preread.5"
    row = note(["E01.1", "E02"], "差额7万元待核。")
    row["records"][0]["gap"] = gap
    output, fixes = protocol.decode(original, json.dumps(row))
    assert not fixes and output["records"][0]["gap"] == gap
    assert roles.validate(original, output) == output
    assert protocol.request(original)[1]["differences"] == wire["differences"]
    assert wire["differences"][0]["status"] == "pending_verification"


@pytest.mark.parametrize(
    "gap",
    [
        "尚需核实8万元的交付凭证。",
        "核实65万元借款的实际交付方式与对应交易。",
        "核实64万元借款的实际交付方式与对应交易并已收到64万元。",
        "核实64万元借款的实际交付方式，借款人已收到64万元。",
        "核实64万元借款的实际交付方式，仍有7万元尚未支付。",
        "已核实64万元借款的实际交付方式与对应交易。",
        "差额7万元已支付。",
        "已核实7万元的付款记录。",
        "差额7万元无需核实。",
        "尚需核实7万元的交付凭证。对方已承认收款。",
        "差额7万元。已足额交付。",
    ],
)
def test_gap_is_not_a_factual_exemption(gap):
    data = note(["E01.1", "E02"])
    data["records"][0]["gap"] = gap
    with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
        protocol.decode(packet(), json.dumps(data))


def test_difference_status_and_amount_are_not_model_fields():
    for key, value in [
        ("differences", []),
        ("difference_yuan", "80000.00"),
        ("sentence_refs", ["E01.1", "E02"]),
        ("status", "confirmed"),
    ]:
        data = note(["E01.1", "E02"])
        data["records"][0][key] = value
        with pytest.raises(protocol.ProtocolError, match="OUTPUT_FORMAT"):
            protocol.decode(packet(), json.dumps(data))


def test_difference_guide_locates_the_exact_sentences_without_supplying_citations():
    ctx = context()
    ctx["sources"][2]["text"] = "用途待核。金额21.25元。"
    ctx["sources"][3]["text"] = "银行记录。金额19.03元。签名待核。"
    original = reply(ctx, "preread", [])[0]
    frozen = deepcopy(original)
    system, wire = protocol.request(original)
    assert "sentence_refs" in system and "21.25" not in system
    (pair,) = wire["differences"]
    assert pair["sentence_refs"] == ["E01.2", "E02.2"]
    assert pair["difference_yuan"] == "2.22"
    assert original == frozen
    for refs in (["E01.1", "E02.2"], ["E01.2"], ["L01"]):
        with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
            protocol.decode(original, json.dumps(note(refs, "差额2.22元待核。")))
    content = note(pair["sentence_refs"], "差额2.22元待核。")
    output, fixes = protocol.decode(original, json.dumps(content))
    assert not fixes
    assert [r["quote"] for r in output["records"][0]["refs"]] == [
        "金额21.25元。",
        "金额19.03元。",
    ]


def test_old_prompt_cannot_start_or_decode_with_current_rules():
    old = packet() | {"skill_version": "C20.preread.4"}
    with pytest.raises(protocol.ProtocolError, match="OUTPUT_BINDING"):
        protocol.request(old)
    with pytest.raises(protocol.ProtocolError, match="OUTPUT_BINDING"):
        protocol.decode(old, json.dumps(note(["E02"])))


def test_amount_cannot_be_attributed_to_a_neighbouring_sentence():
    original = packet()
    refs = ["E01.1", "E01.2"]
    data = note(["E01.1", "E02"], "差额7万元待核。")
    data["records"].extend(note(refs, "E01.1记载64万元。")["records"])
    protocol.decode(original, json.dumps(data))
    with pytest.raises(protocol.ProtocolError, match="REVIEW_LINK"):
        protocol.decode(original, json.dumps(note(refs, "E01.2记载64万元。")))


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("1000", "800"),
        ("3800.42", "1198.37"),
        ("570000", "640000"),
        ("10000.00", "9999.99"),
        ("1870.10", "968.60"),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_amount_controls_across_sources_and_order(a, b, reverse):
    """金额可反向、精确到分，分句、原文和限定语要求始终相同。"""
    ctx = context()
    ctx["rows"][0].update(support=["E07"], counter=["E81"])
    ctx["sources"][2].update(alias="E07", text=f"办理人待核。票据载明{a}元。")
    ctx["sources"][3].update(alias="E81", text=f"凭证显示{b}元。用途待核。")
    if reverse:
        ctx["sources"].reverse()
    original = reply(ctx, "preread", [])[0]
    _, wire = protocol.request(original)
    (pair,) = wire["differences"]
    delta = abs(Decimal(a) - Decimal(b))
    refs = ["E07.2", "E81.1"]
    assert pair["sentence_refs"] == refs and Decimal(pair["difference_yuan"]) == delta
    base = f"差额{delta:.2f}元待核。"
    for action in ("请补充足额交付的凭证。", "尚缺现金付款记录。"):
        data = note(refs, base + action)
        output, fixes = protocol.decode(original, json.dumps(data))
        assert not fixes and output["records"][0]["text"] == base + action
    for text, cited, rule in (
        (base, refs[:1], "GAP_EVIDENCE"),
        (base, ["E07.1", "E81.1"], "GAP_EVIDENCE"),
        (f"差额{delta:.2f}元。", refs, "GAP_QUALIFIER"),
        (base + "剩余部分已结清。", refs, "PERFORMANCE"),
        (base + "借款人没有付款。", refs, "PERFORMANCE"),
        (base + "另以现金交付。", refs, "PERFORMANCE"),
        (f"差额{delta + Decimal('0.01'):.2f}元待核。", refs, "AMOUNT"),
    ):
        with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM") as err:
            protocol.decode(original, json.dumps(note(cited, text)))
        assert err.value.rule == rule


def test_gap_requires_both_amount_passages_and_does_not_change_body_rule():
    for refs in [["E01.1"], ["E01.2", "E02"], ["E02"]]:
        data = note(refs)
        data["records"][0]["gap"] = "尚需核实7万元的交付凭证。"
        with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
            protocol.decode(packet(), json.dumps(data))
    data = note(["E01.1", "E02"], "差额7万元。")
    with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
        protocol.decode(packet(), json.dumps(data))


@pytest.mark.parametrize(
    ("refs", "error_index"),
    [
        (["E01"], 0),
        (["E02"], 0),
        (["L01"], 0),
        (["F01", "E01"], 0),
        (["E01", "E02"], None),
        (["E02", "E01"], None),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_preread_difference_cannot_borrow_another_records_refs(
    refs, error_index, reverse
):
    """虚构对照。相邻记录已列全依据，当前意见仍须独立支持其金额。"""
    ctx = context()
    ctx["sources"][3]["text"] = "回单记载57万元。"
    original = reply(ctx, "preread", [])[0]
    data = note(refs, "差额70000.00元待核。")
    data["records"].append(note(["E01", "E02"], "差额7万元待核。")["records"][0])
    if reverse:
        data["records"].reverse()
    if error_index is None:
        for single in data["records"]:
            result, fixes = protocol.decode(
                original, json.dumps(data | {"records": [single]})
            )
            assert len(result["records"]) == 1 and not fixes
        with pytest.raises(protocol.ProtocolError, match="GAP_REPEATED") as err:
            protocol.decode(original, json.dumps(data))
        assert err.value.index == 1
    else:
        with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM") as err:
            protocol.decode(original, json.dumps(data))
        assert err.value.index == (1 if reverse else error_index)
        assert (err.value.field, err.value.rule) == ("text", "GAP_EVIDENCE")


@pytest.mark.parametrize(
    ("extra", "refs", "text", "failure"),
    [
        (False, ["L01"], "差额7万元待核。", "GAP_EVIDENCE"),
        (True, ["L01"], "差额7万元待核。", "AMOUNT"),
        (False, ["E01", "E02"], "差额7万元。", "GAP_QUALIFIER"),
        (False, ["E01", "E02"], "差额7万元待核。", None),
        (True, ["E01", "E02"], "差额7万元待核。", "GAP_EVIDENCE"),
        (True, ["E01", "E02", "E03"], "三份材料的交易对应关系待核。", None),
    ],
)
def test_evidence_count_and_citation_scope(extra, refs, text, failure):
    """只改变材料数量、引用和限定语。没有模型调用，不能推断模型生成质量。"""
    ctx = context()
    ctx["sources"][3]["text"] = "转账回单金额为57万元。"
    if extra:
        ctx["sources"].append(
            ctx["sources"][2] | {"alias": "E03", "text": "另一张回单金额为7万元。"}
        )
        ctx["rows"][0]["support"].append("E03")
    original = reply(ctx, "preread", [])[0]
    _, wire = protocol.request(original)
    if extra:
        assert wire["differences"] == []
    else:
        (pair,) = wire["differences"]
        assert pair["difference_yuan"] == "70000.00"
        assert pair["status"] == "pending_verification"
    content = json.dumps(note(refs, text))
    if failure:
        with pytest.raises(protocol.ProtocolError) as exc:
            protocol.decode(original, content)
        assert (exc.value.code, exc.value.rule) == ("UNSUPPORTED_CLAIM", failure)
    else:
        result, fixes = protocol.decode(original, content)
        assert not fixes and result["records"][0]["text"] == text
