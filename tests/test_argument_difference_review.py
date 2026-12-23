"""差额预读按原件对验收。只构造虚构的输入及回执，不读回放或云端配置。"""

import json
from copy import deepcopy
from decimal import localcontext

import pytest
from caseaxis import argument_protocol as protocol
from caseaxis import argument_roles as roles

from tests.test_argument_roles import context, reply


def record(refs, text="差额1200.05元待核。", gap="核对双方的收付款凭证。"):
    return {"refs": refs, "text": text, "gap": gap}


def receipt(*records, uncovered=()):
    return json.dumps(
        {"records": records, "uncovered": list(uncovered)}, ensure_ascii=False
    )


def scenario(*, another=False, shared=False, unpaired=False):
    ctx = context()
    ctx["sources"][2]["text"] = "经办人待查。单据载明5400.05元。时间待核。"
    ctx["sources"][3]["text"] = "汇款记录4200元。"
    if unpaired:
        ctx["sources"][3]["text"] = "金额不详。"
    if another or shared:
        row = ctx["rows"][0] | {"alias": "M02", "element": "另一项核查"}
        ctx["sources"].append(
            ctx["sources"][0] | {"alias": "M02", "text": row["element"]}
        )
        if shared:
            row.update(support=["E02"], counter=["E01"])
        else:
            ctx["sources"].extend(
                [
                    ctx["sources"][2] | {"alias": "E03", "text": "记录3200.05元。"},
                    ctx["sources"][3]
                    | {"alias": "E04", "text": "对账日不明。记载2000元。"},
                ]
            )
            row.update(support=["E03"], counter=["E04"])
        ctx["rows"].append(row)
    return reply(ctx, "preread", [])[0]


def test_generated_preread_reserves_a_distinct_slot_per_pair():
    packet = scenario(another=True)
    before = deepcopy(packet)
    system, wire = protocol.request(packet)
    assert packet == before
    assert "5400.05" not in system and "1200.05" not in system
    schema = json.loads(system.split("JSON Schema。")[-1])["then"]["properties"][
        "records"
    ]
    assert len(schema["prefixItems"]) == schema["minItems"] == 2
    for slot, pair in zip(schema["prefixItems"], wire["differences"], strict=True):
        refs = slot["properties"]["refs"]
        assert refs["items"]["enum"] == pair["sentence_refs"]
        assert refs["minItems"] == refs["maxItems"] == 2 and refs["uniqueItems"]
    assert "不重复差额" in system and "单份材料" in system


def test_one_pair_linked_to_two_elements_is_checked_once():
    packet = scenario(shared=True)
    prompt, wire = protocol.request(packet)
    schema = json.loads(prompt.split("JSON Schema。")[-1])
    assert len(schema["then"]["properties"]["records"]["prefixItems"]) == 1
    assert len(wire["rows"]) == 2
    result, _ = protocol.decode(packet, receipt(record(["E02", "E01.2"])))
    assert len(result["records"]) == 1


def test_twenty_rows_stay_separate_even_when_all_have_the_same_difference():
    """上限内的同额对照。原件、意见和引文次序均可不同。"""
    ctx = context()
    element, _, source, _, law = ctx["sources"]
    row = ctx["rows"][0]
    ctx.update(rows=[], sources=[law])
    replies = []
    for number in range(1, 21):
        key, a, b = f"M{number:02}", f"E{2 * number - 1:02}", f"E{2 * number:02}"
        ctx["rows"].append(
            row | {"alias": key, "facts": [], "support": [a], "counter": [b]}
        )
        ctx["sources"].extend(
            [
                element | {"alias": key},
                source | {"alias": a, "text": f"签名待查。金额{number + 1000}.01元。"},
                source | {"alias": b, "text": f"金额{number + 1000}.00元。"},
            ]
        )
        replies.append(record([b, a + ".2"], "差额0.01元待核。"))
    ctx["sources"].reverse()
    packet = reply(ctx, "preread", [])[0]
    prompt, wire = protocol.request(packet)
    schema = json.loads(prompt.split("JSON Schema。")[-1])["then"]["properties"][
        "records"
    ]
    assert (
        len(wire["differences"])
        == len(schema["prefixItems"])
        == schema["minItems"]
        == 20
    )
    assert roles.fits(packet, {"input_limit": 24576})
    assert not roles.fits(packet, {"input_limit": 1024})
    result, fixes = protocol.decode(packet, receipt(*reversed(replies)))
    assert not fixes and len(result["records"]) == 20
    assert result["records"][0]["refs"][0]["alias"] == "E40"
    with pytest.raises(protocol.ProtocolError, match="GAP_MISSING"):
        protocol.decode(packet, receipt(*replies[:-1]))
    with pytest.raises(protocol.ProtocolError, match="GAP_REPEATED"):
        protocol.decode(packet, receipt(*replies[:-1], replies[0]))


def test_two_pairs_of_the_same_value_keep_independent_references():
    packet = scenario(another=True)
    rows = [
        record(["E01.2", "E02"]),
        record(["E03", "E04.2"]),
        record(["L01"], "适用条件待核。", "查明规则版本。"),
        record(["E01.1"], "经办人待查。", "向经办方核对身份。"),
    ]
    result, fixes = protocol.decode(packet, receipt(*rows))
    assert not fixes
    assert [r["text"] for r in result["records"]] == [r["text"] for r in rows]
    assert [[r["alias"] for r in t["refs"]] for t in result["records"]] == [
        ["E01", "E02"],
        ["E03", "E04"],
        ["L01"],
        ["E01"],
    ]
    assert roles.validate(packet, result) == result
    for changed in (
        result["records"][:1],
        result["records"] + [result["records"][0] | {"key": "I05"}],
    ):
        with pytest.raises(ValueError, match="INVALID_ROLE_RESULT"):
            roles.validate(packet, result | {"records": changed})


@pytest.mark.parametrize(
    ("records", "code"),
    [
        ([record(["E01.2", "E02"])], "GAP_MISSING"),
        ([record(["E01.2", "E02"]), record(["E02", "E01.2"])], "GAP_REPEATED"),
        ([record(["E01.2", "E02", "E03", "E04.2"])], "GAP_MIXED"),
        ([record(["E01.2", "E04.2"])], "UNSUPPORTED_CLAIM"),
        ([record(["E01.1", "E02"])], "UNSUPPORTED_CLAIM"),
        ([record(["L01"])], "UNSUPPORTED_CLAIM"),
        (
            [record(["E01.2", "E02"], "差额1200.05元待核。差额1200.05元待核。")],
            "GAP_REPEATED",
        ),
    ],
)
def test_separate_checks_are_not_interchangeable(records, code):
    packet = scenario(another=True)
    raw = receipt(*records)
    with pytest.raises(protocol.ProtocolError) as err:
        protocol.decode(packet, raw)
    assert err.value.code == code
    assert "1200" not in err.value.reason()


def test_uncovered_evidence_never_fabricates_a_comparison():
    packet = scenario()
    row = record(["E02"], "汇款记录4200元。", "核对收款人。")
    result, _ = protocol.decode(packet, receipt(row, uncovered=["E01"]))
    assert result["uncovered"] == ["E01"]
    assert len(result["records"]) == 1 and result["records"][0]["text"] == row["text"]
    with pytest.raises(protocol.ProtocolError, match="GAP_MISSING"):
        protocol.decode(packet, receipt(row))


def test_no_usable_comparison_and_practice_do_not_acquire_slots():
    for packet in (
        scenario(unpaired=True),
        reply(scenario()["context"] | {"practice": True}, "preread", [])[0],
    ):
        prompt, _ = protocol.request(packet)
        schema = json.loads(prompt.split("JSON Schema。")[-1])
        assert (
            "then" not in schema
            and "prefixItems" not in schema["properties"]["records"]
        )
        result, _ = protocol.decode(packet, receipt(record(["E01.1"], "核实经办人。")))
        assert result["records"][0]["key"] == "I01"


def test_partial_coverage_still_requires_the_other_pair():
    packet = scenario(another=True)
    note = record(["E01.1"], "经办人待查。")
    pair = record(["E03", "E04.2"])
    result, fixes = protocol.decode(packet, receipt(note, pair, uncovered=["E02"]))
    assert not fixes and result["uncovered"] == ["E02"]
    assert [row["text"] for row in result["records"]] == [note["text"], pair["text"]]
    with pytest.raises(protocol.ProtocolError, match="GAP_MISSING"):
        protocol.decode(packet, receipt(note, uncovered=["E02"]))
    with pytest.raises(protocol.ProtocolError, match="OUTPUT_COVERAGE"):
        protocol.decode(packet, receipt(pair, uncovered=["E03"]))


def test_a_neutral_opinion_cannot_repeat_the_comparison_in_its_gap():
    packet = scenario()
    pair = record(["E01.2", "E02"])
    for note in (
        record(pair["refs"], "核实签章。", "差额1200.05元待核。"),
        record(pair["refs"], "核实签章。", "请补充1200.05元的收款凭证。"),
        record(["E01.2", "E02", "L01"]),
        record(["F01", "E01.2", "E02"]),
    ):
        with pytest.raises(protocol.ProtocolError, match="GAP_MIXED") as err:
            protocol.decode(packet, receipt(pair, note))
        assert (err.value.index, err.value.field) == (1, "records")


def test_same_number_can_be_a_source_amount_and_a_difference():
    ctx = scenario()["context"]
    ctx["sources"][2]["text"] = "首笔记载8400元。"
    packet = reply(ctx, "preread", [])[0]
    pair = record(["E01", "E02"], "差额4200元待核。")
    note = record(["E02"], "汇款记录4200元。", "请补充4200元的汇款凭证。")
    result, _ = protocol.decode(packet, receipt(pair, note))
    assert len(result["records"]) == 2
    with pytest.raises(protocol.ProtocolError, match="GAP_MISSING"):
        protocol.decode(packet, receipt(note))
    with pytest.raises(protocol.ProtocolError) as err:
        protocol.decode(packet, receipt(pair, note | {"text": pair["text"]}))
    assert err.value.rule == "GAP_EVIDENCE"


def test_decimal_precision_does_not_round_quoted_amounts_or_differences():
    packet = scenario()
    with localcontext() as context:
        context.prec = 4
        pair = record(["E01.2", "E02"], "差额0.120005万元待核。")
        note = record(["E01.2"], "记载5400.05元。")
        out, _ = protocol.decode(packet, receipt(pair, note))
        assert [r["text"] for r in out["records"]] == [pair["text"], note["text"]]
        with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
            protocol.decode(packet, receipt(pair, note | {"text": "记载5400.06元。"}))


def test_different_values_cannot_be_swapped_between_two_valid_pairs():
    ctx = scenario(another=True)["context"]
    ctx["sources"][-1]["text"] = "第二份记载1500元。"
    packet = reply(ctx, "preread", [])[0]
    a = record(["E01.2", "E02"])
    b = record(["E03", "E04"], "差额1700.05元待核。")
    original, _ = protocol.decode(packet, receipt(b, a))
    assert [r["text"] for r in original["records"]] == [b["text"], a["text"]]
    with pytest.raises(protocol.ProtocolError) as err:
        protocol.decode(
            packet, receipt(a | {"refs": b["refs"]}, b | {"refs": a["refs"]})
        )
    assert err.value.rule == "GAP_EVIDENCE" and err.value.index == 0


def test_v7_pattern_rejected_but_uncited_gap_is_not_inserted_in_other_records():
    original = scenario()
    law = record(["L01"], "规则的适用前提待查。", "请核对规则适用条件。")
    note = record(["E01.2"], "单据载明5400.05元。", "核对单据的来源。")
    pair = record(["E01.2", "E02"])
    for ref in (law, note):
        with pytest.raises(protocol.ProtocolError) as err:
            protocol.decode(
                original, receipt(pair, ref | {"text": ref["text"] + pair["text"]})
            )
        assert err.value.index == 1 and err.value.code == "UNSUPPORTED_CLAIM"
        assert err.value.rule == "GAP_EVIDENCE"
    result, fixes = protocol.decode(original, receipt(pair, note, law))
    assert not fixes
    assert [r["text"] for r in result["records"]] == [
        pair["text"],
        note["text"],
        law["text"],
    ]
    assert [r["alias"] for r in result["records"][-1]["refs"]] == ["L01"]


@pytest.mark.parametrize("removed", ["E01", "E02"])
def test_storage_rechecks_both_originals_and_reports_the_affected_record(removed):
    packet = scenario()
    note = record(["E01.2"], "单据载明5400.05元。", "核对单据的来源。")
    pair = record(["E01.2", "E02"])
    output, _ = protocol.decode(packet, receipt(note, pair))
    refs = output["records"][1]["refs"]
    assert {ref["alias"] for ref in refs} == {"E01", "E02"}
    refs[:] = [ref for ref in refs if ref["alias"] != removed]
    with pytest.raises(roles.PrereadError) as err:
        roles.validate(packet, output)
    assert (err.value.code, err.value.index) == ("GAP_EVIDENCE", 1)
    assert len(refs) == 1


@pytest.mark.parametrize(
    "question",
    [
        "需向请求方核实借条的签署与实际交付的对应关系。",
        "建议向借款人查明借条出具时间与实际交付时间的关系。",
        "请向双方核对是否存在现金交付、分次转账或其他支付凭证。",
        "需向请求方核实是否另有现金交付或银行转账记录。",
        "应由原告提供实际交付的完整证据链及相应的法律依据。",
        "请向出借人调取实际交付的证明材料。",
        "需由请求方补充实际交付的证据以满足规则要求。",
        "核实实际交付。",
        "请向借款人查明借条的形成与实际交付的关系。",
        "转账回单未区分已付、未付或尚欠的金额。",
        "请向双方核对借条原件及与实际交付的对应关系。",
        "材料本身缺少关于已付、未付或尚欠的直接记载。",
        "应由原告提供实际交付的书面证据及其适用的依据。",
    ],
)
def test_neutral_requests_preserved_in_precheck(question):
    packet = scenario()
    pair = record(["E01.2", "E02"], gap=question)
    out, fixes = protocol.decode(packet, receipt(pair))
    assert not fixes and out["records"][0]["gap"] == question
    assert roles.validate(packet, out) == out


@pytest.mark.parametrize(
    "claim",
    [
        "需向请求方核实借条内容，但借款人已收到款项。",
        "请向双方核对是否另有现金交付，实际上已付清。",
        "需向请求方核实是否存在现金交付、分次转账或其他支付凭证。款项未付。",
        "请向出借人调取已足额交付的证明材料。",
        "应由原告提供实际交付的完整证据链，但借款人已经付款。",
        "需由请求方补充实际交付的证据即可认定已付清。",
        "借条签署即为实际交付，已付清。",
        "回单未区分已付、未付或尚欠的金额，但已付款。",
        "转账回单确认已付、未付或尚欠的金额。",
        "无需核实实际交付。",
        "核实后确认实际交付。",
        "回单证实差额部分尚欠。",
        "该笔款项未付。",
        "提供现金交付。",
        "需向双方核对借条原件及与实际交付的对应关系，款已付清。",
        "回单已经明确已付、未付或尚欠的金额。",
        "规则要求核对实际交付，因而确认已经支付。",
    ],
)
@pytest.mark.parametrize("field", ["text", "gap"])
def test_request_must_not_cover_an_unverified_claim(claim, field):
    pair = record(["E01.2", "E02"])
    pair[field] += claim
    with pytest.raises(protocol.ProtocolError) as err:
        protocol.decode(scenario(), receipt(pair))
    assert (err.value.code, err.value.field, err.value.rule) == (
        "UNSUPPORTED_CLAIM",
        field,
        "PERFORMANCE",
    )
    assert claim not in err.value.reason()


def test_rule_can_require_verification_but_cannot_prove_payment():
    packet = scenario()
    pair = record(["E01.2", "E02"])
    rule = record(["L01"], "L01规则要求核对实际交付。", "查明适用条件。")
    protocol.decode(packet, receipt(pair, rule))
    for text in (
        "L01规则确认实际交付。",
        "L01规则要求核对已交付。",
        "L01规则要求核对实际交付，已经付清。",
    ):
        with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
            protocol.decode(packet, receipt(pair, rule | {"text": text}))


@pytest.mark.parametrize(
    "pending",
    [
        "证据不足以说明已付、未付或尚欠的具体依据。",
        "请向出借人补充实际交付的证据以核实适用的条件。",
    ],
)
def test_unclear_language_requires_review_and_does_not_mask_later_failure(pending):
    packet = scenario()
    pair = record(["E01.2", "E02"], gap=pending)
    with pytest.raises(protocol.ProtocolError) as err:
        protocol.decode(packet, receipt(pair))
    assert (err.value.code, err.value.rule) == ("REVIEW_LANGUAGE", "PERFORMANCE")
    bad = pair | {"gap": pending + "借款人已收到款项。"}
    with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
        protocol.decode(packet, receipt(bad))


def test_conclusions_embedded_in_requests_still_rejected():
    packet = scenario()
    for phrase in (
        "请补充实际交付的证据证明已付清符合法律要求。",
        "证据不足但已付款，已付、未付或尚欠的直接依据待核。",
    ):
        with pytest.raises(protocol.ProtocolError, match="UNSUPPORTED_CLAIM"):
            protocol.decode(packet, receipt(record(["E01.2", "E02"], gap=phrase)))
