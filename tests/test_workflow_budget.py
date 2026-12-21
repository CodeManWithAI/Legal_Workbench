"""DS-06 本地核对累计占用，不授权调用，不写入预算账户。"""

from decimal import Decimal

import pytest
from caseaxis.semantic_policy import Limits, Spend

ZERO = Decimal(0)
EMPTY = Spend(ZERO, ZERO, ZERO)


@pytest.mark.parametrize(
    "used,level",
    [
        ("4.999999", 0),
        ("5", 50),
        ("7.999999", 50),
        ("8", 80),
        ("8.999999", 80),
        ("9", 90),
        ("10", 100),
    ],
)
def test_case_bands(used, level):
    limits = Limits()
    case = Spend(Decimal(used) - Decimal(1), Decimal(1), ZERO)
    result = limits.preview(case, EMPTY, Decimal("0.000001"))
    assert result["warning"] == level
    assert result["case_limit"] == "10.00" and result["item_limit"] == "1.00"
    assert result["blocked_by"] == ("CASE_LIMIT" if level == 100 else None)


def test_item_includes_all_batches_and_never_double_counts_pending():
    case = Spend(Decimal(4), Decimal("0.70"), Decimal("0.50"))
    item = Spend(Decimal("0.25"), Decimal("0.70"), Decimal("0.50"))
    limits = Limits()
    plan = limits.preview(case, item, Decimal("0.05"))
    assert (
        plan["warning"] == 0
        and plan["blocked_by"] is None
        and plan["pending"] == "0.50"
    )
    case = Spend(Decimal("4.50"), Decimal("0.20"), ZERO)
    item = Spend(Decimal("0.75"), Decimal("0.20"), ZERO)
    assert limits.preview(case, item, Decimal("0.05"))["blocked_by"] is None
    assert limits.preview(case, item, Decimal("0.050001"))["blocked_by"] == "ITEM_LIMIT"
    assert (
        Limits(item=Decimal(2)).preview(case, item, Decimal("0.06"))["blocked_by"]
        is None
    )
    assert (
        Limits(case=Decimal("4.73")).preview(case, item, Decimal("0.04"))["blocked_by"]
        == "CASE_LIMIT"
    )
    with pytest.raises(ValueError):
        limits.preview(EMPTY, item, Decimal("0.01"))
    with pytest.raises(ValueError):
        limits.preview(case, None, Decimal("0.01"))
    with pytest.raises(ValueError):
        Spend(ZERO, ZERO, Decimal("0.30"))


@pytest.mark.parametrize(
    "value", [None, 1, True, ZERO, Decimal(-1), Decimal("0.0000001"), Decimal("NaN")]
)
def test_unpriced_or_invalid_reservation(value):
    with pytest.raises(ValueError):
        Limits().preview(EMPTY, EMPTY, value)
