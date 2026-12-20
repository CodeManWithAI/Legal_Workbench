"""仅适用于本轮固定合成样本。按量价格、汇率和受控上限详见 CLOUD.md。"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal

from .policy import Refused

RATE_DAY = date(2026, 12, 20)
CST = timezone(timedelta(hours=8))
FX = Decimal("6.7234")
FX_CEILING = Decimal(10)
MICRO = Decimal("0.000001")


@dataclass(frozen=True)
class Rate:
    currency: str
    input: str
    output: str
    cache: str
    input_cap: int
    output_cap: int

    def price(self, incoming: int, outgoing: int, cached: int) -> Decimal:
        return (
            (incoming - cached) * Decimal(self.input)
            + outgoing * Decimal(self.output)
            + cached * Decimal(self.cache)
        ) / 1_000_000


# 12 月 20 日为周日，DeepSeek 预占另用高峰价，按本批次约定的本地人民币口径计量。
RATES = {
    "L0": Rate("CNY", "1", "4", "0.02", 2048, 64),
    "L1": Rate("USD", "0.37", "1.25", "0.075", 2048, 128),
    "L3": Rate("USD", "1.4", "4.4", "0.26", 2048, 128),
    "rerank": Rate("CNY", "0.5", "0", "0", 2048, 0),
    "ocr": Rate("CNY", "0.3", "0.5", "0", 8192, 64),
}
AUDIO_PER_SECOND = Decimal("0.00008")
AUDIO_CAP = 10


def _today() -> date:
    return datetime.now(CST).date()


def reserve_cny(capability: str) -> Decimal:
    """调用方还须持久地按批次和物理模型锁定额度。未知或过期费率一律拒绝。"""
    if _today() != RATE_DAY:
        raise Refused("RATE_REVIEW_REQUIRED")
    if capability == "asr":
        return AUDIO_CAP * AUDIO_PER_SECOND
    if capability not in RATES:
        raise Refused("RATE_MISSING")
    rate = RATES[capability]
    if capability == "L0":
        # 同一接口可能用人民币或美元账户。取两种高峰费率折算后的较大值。
        price = max(2, Decimal("0.3") * FX_CEILING)
        output = max(8, Decimal("1.2") * FX_CEILING)
        cost = (rate.input_cap * price + rate.output_cap * output) / 1_000_000
    else:
        cost = rate.price(rate.input_cap, rate.output_cap, 0)
        if rate.currency == "USD":
            cost *= FX_CEILING
    return cost.quantize(MICRO, rounding=ROUND_CEILING)


def estimate(capability: str, usage: dict) -> dict:
    """以供应商返回的用量估算人民币，保留原币和原始精度，不能据此声称已核对实扣。"""
    if capability == "asr":
        seconds = usage["seconds"]
        if type(seconds) is not int or not 0 < seconds <= AUDIO_CAP:
            raise Refused("USAGE_OUTSIDE_RESERVATION")
        raw = seconds * AUDIO_PER_SECOND
        currency = "CNY"
    else:
        rate = RATES[capability]
        currency = rate.currency
        incoming, outgoing, cached = (
            usage[key] for key in ("input_tokens", "output_tokens", "cached_tokens")
        )
        if (
            not all(type(v) is int for v in (incoming, outgoing, cached))
            or not 0 < incoming <= rate.input_cap
            or not 0 <= outgoing <= rate.output_cap
            or not 0 <= cached <= incoming
        ):
            raise Refused("USAGE_OUTSIDE_RESERVATION")
        raw = rate.price(incoming, outgoing, cached)
    fx = FX if currency == "USD" else Decimal(1)
    return {
        "currency": currency,
        "amount": format(raw, "f"),
        "fx": str(fx),
        "cost": format((raw * fx).quantize(MICRO, rounding=ROUND_CEILING), "f"),
        "basis": "provider_usage_at_list_price",
        "rate_version": RATE_DAY.isoformat(),
    }
