"""Versioned exchange format and screenshot-level WeChat candidates."""

from __future__ import annotations

import json
import re
from collections import Counter
from uuid import UUID

from protocol import Rejected, unique_object

FORMAT = "caseaxis.wechat.v1"
MEDIA = {"audio", "image", "video", "file"}
KINDS = MEDIA | {"text", "recalled"}
FIELDS = {"id", "order", "sender", "direction", "time", "type", "text", "attachments"}
DIRECTIONS = {"incoming", "outgoing", "unknown", "system"}
CLOCK = re.compile(
    r"(?:(?:\d{4}年)?\d{1,2}月\d{1,2}日|昨天|今天|前天|星期[一二三四五六日])?(?:下午|上午|晚上)?\d{1,2}[:：]\d\d(?::\d\d)?"
)
ATTACHMENT = re.compile(r"^\[?(?:语音|图片|视频|文件)\]?|^\d{1,2}[″\"”]$")


def valid_string(value, maximum=128, empty=False):
    return (
        isinstance(value, str)
        and (empty or bool(value.strip()))
        and len(value) <= maximum
        and "\x00" not in value
    )


def message_ok(m):
    return (
        isinstance(m, dict)
        and set(m) == FIELDS
        and all(valid_string(m[k]) for k in ("id", "sender"))
        and (
            type(m["order"]) is int
            and 0 < m["order"] <= 2147483647
            and valid_string(m["direction"])
            and m["direction"] in DIRECTIONS
            and valid_string(m["type"])
            and m["type"] in KINDS
            and (m["time"] is None or valid_string(m["time"]))
            and valid_string(m["text"], 64000, True)
            and isinstance(m["attachments"], list)
            and len(m["attachments"]) <= 20
            and all(valid_string(a, 36) for a in m["attachments"])
        )
    )


def exchange(data, attachments, out):
    root = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_object)
    if not isinstance(root, dict) or root.get("version") != FORMAT:
        out.issue("CHAT_VERSION", "暂未支持此聊天导出格式，请保留原件并补录", "BLOCK")
        return
    if (
        set(root) != {"version", "conversation", "messages"}
        or not valid_string(root["conversation"])
        or not isinstance(root["messages"], list)
        or not 0 < len(root["messages"]) <= 10000
    ):
        raise Rejected("请检查聊天记录根字段及消息数量")
    authorized = frozenset(attachments)
    msgs = [m for m in root["messages"] if message_ok(m)]
    if len(msgs) != len(root["messages"]):
        out.issue("CHAT_SCHEMA", "部分消息缺字段或含未知字段，未导入这些消息", "BLOCK")
    ids = Counter(m["id"] for m in msgs)
    orders = Counter(m["order"] for m in msgs)
    previous = None
    for m in sorted(msgs, key=lambda e: e["order"]):
        loc = {
            "type": "message",
            "conversation": root["conversation"],
            "message_id": m["id"],
            "order": m["order"],
        }
        if ids[m["id"]] != 1 or orders[m["order"]] != 1:
            out.issue("CHAT_DUPLICATE", "消息编号或顺序重复，请核对来源", "BLOCK", loc)
            continue
        if previous is not None and m["order"] != previous + 1:
            out.issue("CHAT_GAP", "消息序号不连续，请检查缺失上下文", "SERIOUS", loc)
        previous = m["order"]
        referenced = []
        for item in m["attachments"]:
            try:
                if str(UUID(item)) != item:
                    raise ValueError
            except ValueError:
                out.issue(
                    "CHAT_REFERENCE",
                    "附件须使用同案收件编号，路径或链接不被接受",
                    "BLOCK",
                    loc,
                )
                break
            if item in authorized:
                referenced.append(item)
        else:
            if (m["type"] in MEDIA and not referenced) or len(referenced) != len(
                m["attachments"]
            ):
                out.issue(
                    "CHAT_MISSING", "附件未提供或不可使用，请补齐材料", "SERIOUS", loc
                )
            if m["time"] is None:
                out.issue("CHAT_TIME", "消息没有可核对的原始时间", "NORMAL", loc)
            if not m["text"].strip():
                # The actual type string is a real field in the source, never a fabricated transcription.
                if m["type"] == "text":
                    out.issue(
                        "CHAT_CONTENT",
                        "本条消息无正文，保留消息位置供核对",
                        "NORMAL",
                        loc,
                    )
                    continue
                loc["field"] = "type"
            else:
                loc["field"] = "text"
            out.emit(
                "MESSAGE",
                m[loc["field"]],
                loc,
                method="EXCHANGE",
                format=FORMAT,
                direction=m["direction"],
                sender=m["sender"],
                recorded_time=m["time"],
                message_type=m["type"],
                attachments=referenced,
            )


def bubbles(img, region, units, out):
    """Require strong visual or textual cues; a side alone does not identify a speaker."""
    from PIL import ImageStat

    w, h = img.size
    regions = []
    for u in units:
        loc = u["location"]
        x, y = (
            (loc["x"] - region["x"]) / region["w"],
            (loc["y"] - region["y"]) / region["h"],
        )
        r, t = x + loc["w"] / region["w"], y + loc["h"] / region["h"]
        crop = img.crop(
            (
                max(0, int(x * w)),
                max(0, int(y * h)),
                min(w, int(r * w) + 1),
                min(h, int(t * h) + 1),
            )
        )
        med = ImageStat.Stat(crop).median
        green = med[1] > 160 and med[1] - med[0] > 50 and med[1] - med[2] > 35
        text = re.sub(r"\s+", "", u["text"])
        clock = bool(CLOCK.fullmatch(text))
        system = "撤回了一条消息" in text
        attachment = bool(ATTACHMENT.match(text))
        side = (
            "outgoing"
            if green or (r > 0.75 and x > 0.2)
            else ("incoming" if x < 0.3 and r < 0.8 else "unknown")
        )
        regions.append((u, side, green, clock, system, attachment))
    strong = any(green or system for _, _, green, _, system, _ in regions)
    both = {side for _, side, _, clock, _, _ in regions if not clock}
    if not strong and not (
        any(clock or attachment for _, _, _, clock, _, attachment in regions)
        and {"incoming", "outgoing"} <= both
    ):
        return
    recorded = None
    index = 0
    stamp = None
    for unit, side, green, clock, system, attachment in regions:
        if clock:
            recorded = unit["text"]
            stamp = unit["location"]
            unit["quality"]["role"] = "time"
            continue
        index += 1
        loc = unit["location"]
        loc["order"] = index
        unit["kind"] = "MESSAGE"
        kind = "recalled" if system else "missing_attachment" if attachment else "text"
        unit["quality"].update(
            direction="system" if system else side,
            message_type=kind,
            recorded_time=recorded,
            time_anchor=stamp,
            order_basis="image_y",
            sender=None,
        )
        if attachment:
            out.issue(
                "CHAT_MISSING", "仅见附件提示，需补充真实媒体文件", "SERIOUS", loc
            )
        if system:
            out.issue("CHAT_RECALL", "原图存在撤回提示，请核对上下文", "NORMAL", loc)
        if recorded is None and index == 1:
            out.issue(
                "CHAT_CONTEXT", "截图缺少起始时间或前文，请对照相邻截图", "NORMAL", loc
            )
