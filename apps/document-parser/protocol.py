"""Local parser result contract. Offsets count Unicode code points, never bytes."""

from __future__ import annotations

import math
from typing import Any

MAX_UNITS = 10000
MAX_TEXT = 8000
MAX_DATA = 32 << 20
MAX_OUTPUT = 32 << 20


class Rejected(ValueError):
    """Invalid or unsupported input. Messages must be safe for end users."""


def unique_object(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise Rejected("对象中包含重复字段，请核对原件")
    return out


def rectangle(page, bounds, width, height, **extra):
    """Clip to the original viewport and avoid float overflow at the edge."""
    if min(width, height) <= 0 or page < 1 or not all(map(math.isfinite, bounds)):
        raise Rejected("无法核对原件坐标")
    x, y, right, bottom = bounds
    x, y = max(0.0, x / width), max(0.0, y / height)
    w, h = min(1.0, right / width) - x, min(1.0, bottom / height) - y
    if min(w, h) <= 0:
        raise Rejected("原件区域超出可见范围")
    return dict(type="page", page=page, x=x, y=y, w=w, h=h, **extra)


def bounds(loc):
    return (loc["x"], loc["y"], loc["x"] + loc["w"], loc["y"] + loc["h"])


def union(locations):
    boxes = [bounds(loc) for loc in locations]
    return rectangle(
        locations[0]["page"],
        (
            min(box[0] for box in boxes),
            min(box[1] for box in boxes),
            max(box[2] for box in boxes),
            max(box[3] for box in boxes),
        ),
        1,
        1,
    )


def overlap(a, b):
    x, y, r, t = bounds(a)
    x2, y2, r2, t2 = bounds(b)
    area = max(0, min(r, r2) - max(x, x2)) * max(0, min(t, t2) - max(y, y2))
    return area / min(a["w"] * a["h"], b["w"] * b["h"])


class Result:
    def __init__(self):
        self.parts: list[str] = []
        self.units: list[dict[str, Any]] = []
        self.issues: list[dict[str, Any]] = []

    def issue(self, code, detail, severity="NORMAL", location=None):
        if len(self.issues) >= MAX_UNITS:
            raise Rejected("待核问题过多，请分件处理")
        self.issues.append(
            {
                "code": code,
                "detail": detail,
                "severity": severity,
                "location": location or {},
            }
        )

    def emit(self, kind, text, location, *, method="NATIVE", confidence=None, **meta):
        if not isinstance(text, str) or "\x00" in text:
            raise Rejected("原文需要人工核对编码")
        if not text.strip():
            return
        for index in range(0, len(text), MAX_TEXT):
            if len(self.units) >= MAX_UNITS:
                raise Rejected("本段内容过多，请分件处理")
            value = text[index : index + MAX_TEXT]
            loc = location.copy()
            start = loc.get("start", 0) + index
            loc.update(start=start, end=start + len(value))
            if "byte_start" in loc:
                loc["byte_start"] += len(text[:index].encode("utf-8"))
                loc["byte_end"] = loc["byte_start"] + len(value.encode("utf-8"))
            self.units.append(
                {
                    "kind": kind,
                    "text": value,
                    "location": loc,
                    "quality": dict(method=method, confidence=confidence, **meta),
                    "candidates": [],
                }
            )

    def as_dict(self):
        return {"parts": self.parts, "units": self.units, "issues": self.issues}
