"""Stateless comparison of already-authorized source units.

Callers provide only current, readable groups from one case. IDs are evidence
pointers, never proof of identity, admission, payment, or duplicate delivery.
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation


def _money(value):
    try:
        number = Decimal(str(value))
        return abs(number) if number.is_finite() else None
    except InvalidOperation:
        return None


def _signature(unit):
    fields = unit["quality"].get("fields", {})

    def value(key):
        return (fields.get(key) or {}).get("normalized")

    amount = _money(value("amount"))
    time = value("time")
    if not amount or not time or not value("currency"):
        return None
    parties = (value("payer"), value("payee"))
    if not all(parties):
        return None
    return amount, time, parties, value("currency")


def compare_units(groups: list[dict]) -> list[dict]:
    """Return deterministic, bounded suggestions, without editing any source."""
    proposals = []
    seen = set()
    names = defaultdict(dict)
    payments = defaultdict(dict)
    messages = defaultdict(dict)
    amounts = defaultdict(dict)
    chats = []
    screenshots = []

    def add(kind, label, left, right, detail):
        if len(proposals) >= 500 or left[0] == right[0] or left[1] == right[1]:
            return
        key = (kind, *sorted([left[1], right[1]]))
        if key in seen:
            return
        seen.add(key)
        proposals.append(
            {"kind": kind, "label": label, "unit_ids": [left[1], right[1]], "detail": detail}
        )

    def pairs(mapping, key, source, kind, label, detail):
        bucket = mapping[key]
        for prev in bucket.values():
            add(kind, label, prev, source, detail)
        if len(bucket) < 10:
            bucket.setdefault(source[0], source)

    for group in groups:
        item = str(group["item_id"])
        chat = []
        image = []
        for unit in group["units"]:
            source = (item, str(unit["id"]))
            if unit["kind"] == "MESSAGE":
                q = unit["quality"]
                loc = unit["location"]
                text = re.sub(r"\s+", "", unit["text"])
                conversation = loc.get("conversation")
                chat.append((source, conversation, loc.get("order"), q.get("recorded_time")))
                if len(text) >= 4 and q.get("message_type", "text") == "text":
                    key = (text, q.get("direction"))
                    if loc.get("type") == "page" and key[1] in {"incoming", "outgoing"}:
                        image.append(((loc["page"], loc["y"]), key, source))
                    pairs(
                        messages,
                        key,
                        source,
                        "CHAT_OVERLAP",
                        "相同消息候选",
                        "原话和方向相同，请核对会话、时间和相邻内容。各处原件分别保留",
                    )
            if unit["kind"] == "TRANSACTION":
                key = _signature(unit)
                if key:
                    pairs(
                        payments,
                        key,
                        source,
                        "PAYMENT_MATCH",
                        "流水关联候选",
                        "金额绝对值、时间、币种及双方一致，请核实交易方向和流水编号。不得据此合并或累计",
                    )
            for candidate in unit.get("candidates", []):
                if candidate.get("kind") in {"PERSON", "ORG"} and candidate.get("value"):
                    pairs(
                        names,
                        candidate["value"],
                        source,
                        "IDENTITY",
                        "同名主体待核",
                        "两处名称相同，请核实身份及其依据。不得仅凭同名归并",
                    )
                if candidate.get("kind") == "AMOUNT":
                    amount = _money(candidate.get("normalized"))
                    if amount is None:
                        continue
                    # 相同数额可出现在借条和聊天等不同收件中。按出处留存，
                    # 不让其中一件代替其他原件参与后续差异比较。
                    if amount in amounts or len(amounts) < 64:
                        bucket = amounts[amount]
                        if len(bucket) < 10:
                            bucket.setdefault(item, source)
        if chat:
            chats.append(chat)
        if len(image) > 1:
            screenshots.append(sorted(image))

    # Only suggest ordering on a suffix/prefix overlap in the same direction.
    # At least one non-overlapping line is required on each side. Do not join
    # unrelated screenshots just because one begins later in the day.
    beginnings = defaultdict(list)
    for image in screenshots:
        for width in range(1, min(len(image), 6)):
            prefix = tuple(line[1] for line in image[:width])
            if len(beginnings[prefix]) < 8:
                beginnings[prefix].append(image)
    for image in screenshots:
        for width in range(min(len(image) - 1, 5), 0, -1):
            suffix = tuple(line[1] for line in image[-width:])
            matches = [other for other in beginnings.get(suffix, []) if other is not image]
            if matches:
                for other in matches:
                    add(
                        "CHAT_SEQUENCE",
                        "连续截图顺序候选",
                        image[-width][2],
                        other[0][2],
                        "前图末尾与后图开头原话和方向重叠，请核对原图上下文。顺序仅为建议",
                    )
                break

    # Compare only adjacent portions of one explicit conversation with meaningful
    # sequence numbers. An image-local order is not an export sequence.
    by_conversation = defaultdict(list)
    for chat in chats:
        for entry in chat:
            if entry[1] and type(entry[2]) is int:
                by_conversation[entry[1]].append(entry)
    for entries in by_conversation.values():
        ordered = sorted(entries, key=lambda record: record[2])
        for a, b in itertools.pairwise(ordered):
            if b[2] > a[2] + 1:
                add(
                    "CHAT_GAP",
                    "消息断档待核",
                    a[0],
                    b[0],
                    "同一会话的导出序号不连续，请补查中间消息",
                )
            elif b[2] == a[2]:
                add(
                    "CHAT_OVERLAP",
                    "重复序号待核",
                    a[0],
                    b[0],
                    "同一会话的序号重叠，需要比对两处原件",
                )
    # 与其他关联共用总量限制。优先保留身份、流水和消息顺序线索。
    for low, high in itertools.combinations(sorted(amounts), 2):
        for left, right in itertools.product(amounts[low].values(), amounts[high].values()):
            if len(proposals) >= 500:
                return proposals
            add(
                "AMOUNT_DIFFERENCE",
                "不同金额待核",
                left,
                right,
                "金额不同，请分别核对合同、支付及陈述的原文和用途。不同金额未必矛盾",
            )
    return proposals
