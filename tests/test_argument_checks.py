"""冻结金额差异与明确引用冲突。只使用合成字符串，不访问模型。"""

from decimal import localcontext

import pytest
from caseaxis import argument_roles as roles
from caseaxis.argument_checks import check_record, differences

from tests.test_argument_roles import claim, context, ref, reply


def sample(first="借条载明64万元。", second="回单记载57万元。"):
    ctx = context()
    ctx["sources"][2]["text"] = first
    ctx["sources"][3]["text"] = second
    return ctx


@pytest.mark.parametrize(
    ("first", "second", "value"),
    [
        ("借条64万元。", "回单57万元。", "70000.00"),
        ("本金640,000.01元。", "转账，570，000元。", "70000.01"),
        ("0.0064000001亿元。", "57万元。", "70000.01"),
        ("10.01元。", "10元。", "0.01"),
        ("交易号A01，金额57万元。", "编号B02，64万元。", "70000.00"),
    ],
)
def test_precise_differences(first, second, value):
    ctx = sample(first, second)
    ctx["sources"][3]["kind"] = "unit"
    ctx["rows"][0]["counter"].append("E01")
    ctx["sources"].reverse()
    with localcontext() as settings:
        settings.prec = 4
        assert differences(ctx) == [
            {
                "element": "M01",
                "refs": ["E01", "E02"],
                "difference_yuan": value,
                "status": "pending_verification",
            }
        ]


@pytest.mark.parametrize(
    "first",
    [
        "缺少金额。",
        "记载57万元。",
        "57万元和利息100元。",
        "1美元。",
        "64万港元。",
        "USD 640000元。",
        "约64万元。",
        "64万元以上。",
        "56至64万元。",
        "-64万元。",
        "100万元5角。",
        "64万股。",
        "64,00元。",
        "64.001元。",
        "64万元，另有三万元。",
        "123456789012345678901元。",
        "金额六十四万元。",
        "64万2千元。",
    ],
)
def test_ambiguous_or_identical_amount_no_suggestion(first):
    assert differences(sample(first)) == []


def test_no_deriving_differences_across_rows_or_mixed_sources():
    ctx = sample()
    row = ctx["rows"][0]
    ctx["rows"] = [row | {"counter": []}, row | {"alias": "M02", "support": []}]
    ctx["sources"].append(ctx["sources"][0] | {"alias": "M02"})
    assert differences(ctx) == []
    with pytest.raises(ValueError, match="^UNSUPPORTED_CLAIM$"):
        check_record(ctx, claim(ctx))
    ctx["rows"] = [row]
    row["counter"].append("E03")
    ctx["sources"].append(ctx["sources"][2] | {"alias": "E03", "text": "另有3万元。"})
    assert differences(ctx) == []
    row["counter"] = ["E01"]
    ctx["sources"][1]["text"] = "确认材料记载57万元。"
    assert differences(ctx) == []


def test_only_quoted_evidence_pair_counts():
    ctx = sample("借条载明64万元。签名待核。")
    ctx["sources"][1]["text"] = "借条载明64万元。"
    draft = claim(ctx)
    draft["refs"][1].update(start=len("借条载明64万元。"), quote="签名待核。")
    with pytest.raises(ValueError, match="INVALID_ROLE_RESULT"):
        roles.validate(*reply(ctx, "draft", [draft]))
    with pytest.raises(ValueError, match="^UNSUPPORTED_CLAIM$"):
        check_record(ctx, draft)
    draft.update(text="需查明凭据对应关系。", gap="尚需核实7万元的交付凭证。")
    with pytest.raises(ValueError, match="INVALID_ROLE_RESULT"):
        roles.validate(*reply(ctx, "draft", [draft]))


def test_gap_request_cannot_borrow_amounts_from_another_element():
    ctx = sample()
    ctx["rows"].append(ctx["rows"][0] | {"alias": "M02", "counter": []})
    ctx["parts"] = [claim(ctx) | {"element": "M02"}]
    row = {
        "target": "P01",
        "refs": claim(ctx)["refs"],
        "gap": "需核实7万元的交付凭证。",
    }
    with pytest.raises(roles.GroundingError) as error:
        check_record(ctx, row)
    assert error.value.rule == "GAP_EVIDENCE"


def test_replies_cannot_borrow_from_another_element():
    ctx = sample()
    ctx["rows"].append(ctx["rows"][0] | {"alias": "M02", "counter": []})
    ctx["parts"] = [claim(ctx) | {"element": "M02"}, {"key": "A01", "target": "P01"}]
    record = {"target": "A01", "refs": claim(ctx)["refs"], "text": "差额7万元待核。"}
    with pytest.raises(ValueError, match="^UNSUPPORTED_CLAIM$"):
        check_record(ctx, record)
    ctx["parts"][0]["element"] = "M01"
    assert check_record(ctx, record) is None


@pytest.mark.parametrize(
    "text",
    [
        "64万元和57万元，差额7万元待核。",
        "差额70000.00元待核。",
        "两份材料的金额是否属于同一笔交易？",
    ],
)
def test_normal_statement(text):
    ctx = sample()
    draft = claim(ctx) | {"text": text}
    roles.validate(*reply(ctx, "draft", [draft]))
    assert check_record(ctx, draft) is None


@pytest.mark.parametrize(
    "text",
    [
        "差额64万元待核。",
        "差额8万元待核。",
        "差额7万元已付款，仍待核。",
        "差额7万元。",
        "交易号 TX_9。",
        "依据E99。",
    ],
)
def test_invalid_claim(text):
    ctx = sample()
    with pytest.raises(ValueError, match="^UNSUPPORTED_CLAIM$"):
        check_record(ctx, claim(ctx) | {"text": text})


def test_title_and_article_must_come_from_one_law():
    ctx = sample()
    ctx["sources"][-1]["text"] = "《模拟规则》第一条。"
    ctx["sources"].append(
        {"alias": "L02", "kind": "law", "text": "《另一规则》第二条。", "version": "v1"}
    )
    ctx["rows"][0]["laws"].append("L02")
    draft = claim(ctx) | {"text": "依据《模拟规则》第二条。"}
    roles.validate(*reply(ctx, "draft", [draft]))
    with pytest.raises(ValueError, match="^UNSUPPORTED_CLAIM$"):
        check_record(ctx, draft)
    assert check_record(ctx, draft | {"text": "依据《模拟规则》第一条。"}) is None


def test_alias_and_transaction_conflicts():
    ctx = sample("交易号TX01，记载64万元。", "流水号：TX02，记载57万元。")
    sources = ctx["sources"]
    note = {"refs": [ref(sources[2])], "text": "核对原件", "gap": "E02的主体需核实。"}
    assert check_record(ctx, note) == "REVIEW_LINK"
    assert check_record(ctx, note | {"gap": "E01的主体需核实。"}) is None
    draft = claim(ctx)
    assert check_record(ctx, draft | {"text": "E01载明57万元。"}) == "REVIEW_LINK"
    assert check_record(ctx, draft | {"text": "E01载明64万元，E02记载57万元。"}) is None
    for text in ("两条记载为同一笔交易。", "可以判定为同一流水。"):
        assert check_record(ctx, draft | {"text": text}) == "REVIEW_LINK"
    for text in (
        "不能确定是同一笔。",
        "系同一笔交易？",
        "同一交易尚待核实。",
        "流水号 TX02。",
    ):
        assert check_record(ctx, draft | {"text": text}) is None


def test_article_suffix_is_part_of_identifier():
    ctx = sample()
    ctx["sources"][-1]["text"] = "《模拟规则》第一条之一。"
    draft = claim(ctx)
    for text in ("依据《模拟规则》第一条。", "依据第一条之二。"):
        with pytest.raises(ValueError, match="UNSUPPORTED_CLAIM"):
            check_record(ctx, draft | {"text": text})
    assert check_record(ctx, draft | {"text": "依据《模拟规则》第一条之一。"}) is None


def test_explicit_sentence_number_must_fit_the_selected_span():
    ctx = sample("借条载明64万元。签名待核。")
    first = ref(ctx["sources"][2])
    first.update(quote="借条载明64万元。", end=len("借条载明64万元。"))
    catalog = {
        "E01.1": first,
        "E01.2": ref(ctx["sources"][2])
        | {"start": first["end"], "quote": "签名待核。"},
    }
    note = {"refs": [first], "text": "E01.1载明64万元。"}
    assert check_record(ctx, note, catalog) is None
    assert check_record(ctx, note | {"text": "见E01.2。"}, catalog) == "REVIEW_LINK"
    with pytest.raises(ValueError, match="^UNSUPPORTED_CLAIM$"):
        check_record(ctx, note | {"text": "见E01.3。"}, catalog)


def test_verbatim_quotes_must_not_drop_negation():
    ctx = context()
    with pytest.raises(ValueError, match="^UNSUPPORTED_CLAIM$"):
        check_record(ctx, claim(ctx) | {"text": '摘录"收到57万元"待核。'})
    assert check_record(ctx, claim(ctx) | {"text": '摘录"未收到57万元"待核。'}) is None
