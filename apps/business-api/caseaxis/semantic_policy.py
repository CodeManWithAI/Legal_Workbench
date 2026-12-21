"""最小授权与核对点，所有分支默认留在本机。"""

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from . import ai_billing
from . import semantic_input as source
from .operations import invalid
from .protocol import Problem

PROMPT = "evidence-2"
MODEL = "deepseek-flash"


def ceiling(value):
    if (
        not isinstance(value, str)
        or len(value) > 16
        or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value)
    ):
        invalid()
    try:
        amount = Decimal(value)
        if (
            not amount.is_finite()
            or amount <= 0
            or amount.as_tuple().exponent < -2
            or amount >= Decimal("1e14")
        ):
            invalid()
    except InvalidOperation:
        invalid()
    return amount


@dataclass(frozen=True)
class Spend:
    """以元计的累计占用，未核实费用已经包含在 reserved 内。"""

    settled: Decimal
    reserved: Decimal
    pending: Decimal

    def __post_init__(self):
        for value in (self.settled, self.reserved, self.pending):
            if not isinstance(value, Decimal) or value != ai_billing.money(value):
                raise ValueError("INVALID_USAGE")
        if self.pending > self.reserved:
            raise ValueError("INVALID_USAGE")

    @property
    def used(self):
        return self.settled + self.reserved


@dataclass(frozen=True)
class Limits:
    """语义任务的跨批次限制。每次实际预占仍须由原账本执行并发校验。"""

    case: Decimal = Decimal("10.00")
    item: Decimal = Decimal("1.00")

    def __post_init__(self):
        for value in (self.case, self.item):
            if not isinstance(value, Decimal) or value != ceiling(str(value)):
                raise ValueError("INVALID_LIMIT")

    def preview(self, case: Spend, item: Spend, upper: Decimal):
        """仅限读取同一时点的账本汇总。缺少同件累计值时不得按零计算。"""
        if not isinstance(upper, Decimal) or upper != ai_billing.money(upper) or not upper:
            raise ValueError("NO_RATE")
        if (
            not isinstance(case, Spend)
            or not isinstance(item, Spend)
            or any(
                getattr(item, field) > getattr(case, field)
                for field in ("settled", "reserved", "pending")
            )
        ):
            raise ValueError("INVALID_USAGE")
        warning = ai_billing.warning(
            SimpleNamespace(ceiling=self.case, settled=case.settled, reserved=case.reserved)
        )
        if case.used + upper > self.case:
            reason = "CASE_LIMIT"
        elif item.used + upper > self.item:
            reason = "ITEM_LIMIT"
        else:
            reason = None
        return {
            "case_limit": str(self.case),
            "item_limit": str(self.item),
            "spent": str(case.settled),
            "reserved": str(case.reserved),
            "pending": str(case.pending),
            "warning": warning,
            "blocked_by": reason,
        }


def review(settings):
    if (
        not isinstance(settings, dict)
        or set(settings) != {"enabled", "level", "item_limit", "case_limit"}
        or type(settings["enabled"]) != bool
    ):
        invalid()
    if settings["enabled"] and settings["level"] != "L1":
        raise Problem(403, "DENIED")
    if settings["level"] not in ("", "L1"):
        invalid()
    return settings["enabled"], ceiling(settings["case_limit"]), ceiling(settings["item_limit"])


def packet(lines, levels, enabled, amount=None):
    if (
        enabled is not True
        or not isinstance(lines, list)
        or not 1 <= len(lines) <= 10
        or any(not isinstance(text, str) or not text.strip() for text in lines)
        or levels != ["L1"] * (len(lines) + 1)
    ):
        raise Problem(403, "DENIED")
    return {
        "mode": "estimate" if amount is None else "analyze",
        "lines": lines,
        "levels": levels,
        "authorized": True,
        "reserved": str(amount or 0),
        "prompt": PROMPT,
    }


def estimates(job):
    # 估价走同一份实际请求的模板，估价分支不会读取供应商密钥或发送请求。
    reply = source.gateway("workflow_semantics.py", job, 12)
    if reply.get("model") != MODEL or reply.get("prompt") != PROMPT:
        raise ValueError("NO_RATE")
    try:
        amount = Decimal(reply["upper"])
    except (KeyError, TypeError, InvalidOperation):
        raise ValueError("NO_RATE") from None
    if not amount.is_finite() or amount <= 0:
        raise ValueError("NO_RATE")
    return amount


CLASSES = (
    "付款承诺",
    "已付陈述",
    "否认收款",
    "还款意愿",
    "条件付款",
    "转述",
    "余额陈述",
    "否认说过",
    "未付陈述",
    "证据不足",
)
FIELDS = ("subject", "time", "amount", "action")
NUMBER = "零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟萬億"


def _grounded(content, chunks, amount):
    if not isinstance(chunks, list) or (amount and amount not in chunks):
        return False
    # 逐笔、按序核对。禁止把「十五万」截成「五万」，也不能重复同一处金额。
    cursor = 0
    for chunk in chunks:
        if not isinstance(chunk, str) or not re.fullmatch(
            rf"(?:[+-]?(?:\d{{1,3}}(?:[,，]\d{{3}})+|\d+)(?:\.\d+)?\s*[万亿]?"
            rf"|[{NUMBER}]+(?:点[{NUMBER}]+)?)\s*(?:[元圆块]|(?<=[万亿萬億]))",
            chunk,
        ):
            return False
        match = re.compile(rf"(?<![\d{NUMBER}.]){re.escape(chunk)}(?![元圆块])").search(
            content, cursor
        )
        if not match:
            return False
        cursor = match.end()
    return True


def suggestions(reply, part):
    if (
        not isinstance(reply, dict)
        or reply.get("model") != MODEL
        or reply.get("prompt") != PROMPT
        or not isinstance(reply.get("items"), list)
    ):
        return []
    items = [x for x in reply["items"] if isinstance(x, dict) and type(x.get("id")) is int]
    counts = Counter(x["id"] for x in items)
    notes = []
    for row in items:
        n = row["id"]
        if (
            not 1 <= n <= len(part["lines"])
            or n not in part["positions"]
            or counts[n] != 1
            or set(row) != {"id", "type", "amounts", *FIELDS}
            or row["type"] not in CLASSES
        ):
            continue
        content = part["lines"][n - 1]
        original = {k: row[k] for k in FIELDS}
        if not all(
            isinstance(v, str) and v == v.strip() and v in content for v in original.values()
        ):
            continue
        if not _grounded(content, row["amounts"], row["amount"]):
            continue
        notes.append(
            dict(kind=row["type"], ids=part["positions"][n], amounts=row["amounts"], **original)
        )
    return notes


QUESTIONS = {
    "付款承诺": "是否承诺将来付款，期限和款项性质是什么？",
    "已付陈述": "是否有原始流水印证付款和实际到账？",
    "否认收款": "否认收到的是哪一笔款项？",
    "还款意愿": "还款意愿是否附有明确期限或条件？",
    "条件付款": "付款以什么为条件，是否已经满足？",
    "转述": "能否核对原始发言人及完整表述？",
    "余额陈述": "余额对应哪些原始收支记录？",
    "否认说过": "被否认的原话及上下文是什么？",
    "未付陈述": "尚未支付的款项和对应期间是什么？",
    "证据不足": "还需哪些原始材料才能判断？",
}


def _scope(view, rows):
    return source.digest(
        [
            view.get("id"),
            view.get("item_id"),
            view.get("file_version_id"),
            view.get("source_revision"),
            rows,
            [
                (u["id"], u["location"], u["review"].get("revision"), u["text"])
                for u in view["units"]
            ],
        ]
    )


def prepare_context(view):
    """仅处理当前已授权运行。请求及其原文映射只在内存中保留。"""
    rows = source.collect(view)
    scope = _scope(view, rows)
    links, models = {}, {}
    for start in range(0, len(rows), 128):
        batch = rows[start : start + 128]
        nearby, model = source.related([s["text"] for s in batch])
        if model:
            for i, row in enumerate(batch):
                models[row["ids"][0]] = model
                j = nearby.get(i)
                if j is not None:
                    links[start + i] = start + j
    plans = []
    for part in source.plan(rows, links):
        first = next(iter(part["positions"].values()))[0]
        part.update(scope=scope, embedding_version=models.get(first))
        part["digest"] = _plan_digest(part)
        plans.append(part)
    return plans


def _plan_digest(part):
    return source.digest(
        [
            part["scope"],
            part["lines"],
            part["positions"],
            part["neighbors"],
            part["embedding_version"],
            PROMPT,
        ]
    )


def matches(view, part):
    return bool(
        view
        and part["scope"] == _scope(view, source.collect(view))
        and part["digest"] == _plan_digest(part)
    )


def _compatible(kind, text):
    # 不能仅凭逐字命中“支付”把否定、转述或附条件说法送进已付候选。
    if kind == "已付陈述":
        return bool(
            re.search(
                r"(?:已|刚刚).{0,16}(?:转|汇|付|还款|打款)|[转付还打汇]了|[付还转]过|[付结]清", text
            )
            and not re.search(
                r"未|没|不|无|否认|如果|只要|等到|承诺|答应|保证|将于|下周|明天|转述|据说|听说|说过|告诉|[他她]说|[跟对向]我说|[?？]",
                text,
            )
        )
    if kind == "付款承诺":
        return not re.search(r"否认|不承诺|没答应|如果|只要|等到|转述|据说|听说|[他她]说", text)
    return True


def review_candidates(view, plans, replies):
    """仅供核权后的阅读页使用。回执不能增添定位、身份、金额或正式决定。"""
    if not plans or len(plans) != len(replies):
        return []
    rows = source.collect(view)
    scope = _scope(view, rows)
    current = {tuple(row["ids"]): row for row in rows}
    units = {u["id"]: u for u in view["units"]}
    notes = {}
    for part, reply in zip(plans, replies, strict=True):
        if part["scope"] != scope or part["digest"] != _plan_digest(part):
            return []
        for note in suggestions(reply, part):
            ids = tuple(note["ids"])
            row = current.get(ids)
            if not row or ids in notes:
                continue
            kind = note["kind"]
            if not _compatible(kind, row["text"]):
                continue
            category = {
                "MESSAGE": "聊天记录",
                "TRANSCRIPT": "视听资料",
                "TRANSACTION": "交易记录",
            }.get(units[ids[0]]["kind"], "书证")
            other = part["neighbors"].get(ids[0], [])
            notes[ids] = {
                **note,
                "versions": row["versions"],
                "summary": {"title": kind + "待核", "category": category, "excerpt": row["text"]},
                "question": QUESTIONS[kind],
                "related_ids": other,
                "hint": "相似原话，需核对是否同一事项" if other else "",
            }
    for note in notes.values():
        other = notes.get(tuple(note["related_ids"]))
        if not other:
            continue
        if note["amounts"] and other["amounts"] and note["amounts"] != other["amounts"]:
            note["hint"] = "金额表述不同，请先核对交易与计量单位"
        elif note["kind"] != other["kind"]:
            note["hint"] = "陈述类型不同，请核对主体、时间和履行情况"
    return list(notes.values())
