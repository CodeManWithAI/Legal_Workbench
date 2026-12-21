"""Optional local table structure. OCR text boxes remain the authoritative pointers."""

from __future__ import annotations

import io
import logging
import math
from contextlib import redirect_stderr
from functools import lru_cache
from pathlib import Path

import cv2
import install_structure
import numpy as np
from protocol import overlap, rectangle

THREADS = {"inter_op_num_threads": 1, "intra_op_num_threads": 2}


def read_gap(img, polygon, left, top, region, cell):
    """Try detection again inside a missing cell. Never infer text from a neighbour."""
    from ocr import engine

    height, width = img.shape[:2]
    pts = polygon.reshape(-1, 2).astype(float) + (left, top)
    x, y = np.maximum(np.floor(pts.min(axis=0)).astype(int), 0)
    r, b = np.minimum(np.ceil(pts.max(axis=0)).astype(int), (width, height))
    if r - x < 28 or b - y < 18:
        return None
    crop = img[y:b, x:r].copy()
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    if (
        np.std(gray[(b - y) // 5 : 4 * (b - y) // 5, (r - x) // 6 : 5 * (r - x) // 6])
        < 8
    ):
        return None
    # A short header may fail full-line detection twice. Exclude ruling lines
    # and recognize only the foreground within the predicted cell.
    ink = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    ink[: max(2, ink.shape[0] // 8)] = 0
    ink[-max(2, ink.shape[0] // 8) :] = 0
    ink[:, : max(2, ink.shape[1] // 16)] = 0
    ink[:, -max(2, ink.shape[1] // 16) :] = 0
    sx, sy, sw, sh = cv2.boundingRect(ink)
    if min(sw, sh) < 8:
        return None
    x1, y1 = max(0, sx - 4), max(0, sy - 4)
    x2, y2 = min(sx + sw + 4, crop.shape[1]), min(sy + sh + 4, crop.shape[0])
    points = [[x1, y1], [x2, y2]]
    rows, _ = engine()(crop[y1:y2, x1:x2], use_det=False)
    if not rows or len(rows) != 1:
        return None
    text, score = rows[0]
    if score < 0.85 or not text.strip():
        return None
    points = (np.asarray(points) + (x, y)) / (width, height)
    points = points * (region["w"], region["h"]) + (region["x"], region["y"])
    loc = rectangle(region["page"], (*points.min(axis=0), *points.max(axis=0)), 1, 1)
    return {
        "kind": "OCR",
        "text": text,
        "location": loc,
        "quality": {
            "method": "OCR",
            "confidence": round(float(score), 6),
            "engine": "PP-OCRv4",
            "cell": cell,
            "pass": "crop",
        },
    }


@lru_cache(maxsize=1)
def models():
    import rapid_layout as rl
    import rapid_table as rt

    model = Path(rl.__file__).resolve().parent / "models" / "layout_cdla.onnx"
    if not model.is_file() or not install_structure.valid():
        raise FileNotFoundError
    layout = rl.RapidLayout(model_dir_or_path=str(model), engine_cfg=THREADS.copy())
    table = rt.RapidTable(
        rt.RapidTableInput(
            model_type=rt.ModelType.PPSTRUCTURE_ZH,
            model_dir_or_path=str(install_structure.DEST),
            engine_cfg=THREADS.copy(),
            use_ocr=False,
        )
    )
    return layout, table


def map_cells(image, region, units, out):
    if len(units) < 4 or any(u["kind"] == "MESSAGE" for u in units):
        return
    width, height = image.size
    if min(width, height) < 150 or max(width, height) / min(width, height) > 5:
        return
    scaled = image.copy()
    scaled.thumbnail((1200, 1200))
    gray = np.asarray(scaled.convert("L"))
    mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    # Only pay the extra inference cost on ruled grids or recurring aligned text.
    aligned = {}
    for u in units:
        loc = u["location"]
        key = round(loc["x"] * 24)
        aligned.setdefault(key, set()).add(round(loc["y"] * 30))
    horizontal = cv2.morphologyEx(
        mask, cv2.MORPH_OPEN, np.ones((1, max(30, scaled.width // 6)), np.uint8)
    )
    vertical = cv2.morphologyEx(
        mask, cv2.MORPH_OPEN, np.ones((max(30, scaled.height // 6), 1), np.uint8)
    )
    if (
        cv2.countNonZero(horizontal) < scaled.width
        or cv2.countNonZero(vertical) < scaled.height
    ) and sum(len(lines) >= 3 for lines in aligned.values()) < 3:
        return
    # Third-party formatters print progress and local file paths; neither belongs in the protocol.
    original = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        with redirect_stderr(io.StringIO()):
            layout, table = models()
            img = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
            regions = layout(img)
            table_no = 0
            retries = 0
            for name, bbox in zip(
                regions.class_names or [], regions.boxes or [], strict=True
            ):
                if name != "table":
                    continue
                left, top, right, bottom = [round(v) for v in bbox]
                left, top = max(0, left), max(0, top)
                right, bottom = min(width, right), min(height, bottom)
                if right <= left or bottom <= top:
                    continue
                table_no += 1
                if table_no > 8:
                    out.issue(
                        "TABLE_LIMIT",
                        "表格区域过多，请逐一核对剩余内容",
                        "SERIOUS",
                        region,
                    )
                    break
                result = table(img[top:bottom, left:right])
                boxes = result.cell_bboxes[0]
                indices = result.logic_points[0]
                hits = 0
                for polygon, index in zip(boxes, indices, strict=True):
                    points = polygon.reshape(-1, 2).astype(float)
                    points = (points + (left, top)) / (width, height)
                    points = points * (region["w"], region["h"]) + (
                        region["x"],
                        region["y"],
                    )
                    extents = (*points.min(axis=0), *points.max(axis=0))
                    if (
                        not all(math.isfinite(v) for v in extents)
                        or min(np.ptp(points, axis=0)) <= 0
                    ):
                        continue
                    box = rectangle(region["page"], extents, 1, 1)
                    matched = False
                    for u in units:
                        loc = u["location"]
                        cx, cy = loc["x"] + loc["w"] / 2, loc["y"] + loc["h"] / 2
                        if (
                            not box["x"] <= cx <= box["x"] + box["w"]
                            or not box["y"] <= cy <= box["y"] + box["h"]
                            or overlap(box, loc) < 0.55
                            or "cell" in u["quality"]
                        ):
                            continue
                        matched = True
                        u["quality"]["cell"] = {
                            "model": "PP-Structure zh",
                            "table": table_no,
                            "row": int(index[0]) + 1,
                            "last_row": int(index[1]) + 1,
                            "column": int(index[2]) + 1,
                            "last_column": int(index[3]) + 1,
                        }
                    if not matched and retries < 12:
                        retries += 1
                        cell = {
                            "model": "PP-Structure zh",
                            "table": table_no,
                            "row": int(index[0]) + 1,
                            "last_row": int(index[1]) + 1,
                            "column": int(index[2]) + 1,
                            "last_column": int(index[3]) + 1,
                        }
                        recovery = read_gap(img, polygon, left, top, region, cell)
                        if recovery and not any(
                            overlap(recovery["location"], u["location"]) > 0.5
                            for u in units
                        ):
                            units.append(recovery)
                            matched = True
                    hits += int(matched)
                if hits < len(boxes):
                    out.issue(
                        "TABLE_GAPS",
                        "部分表格位置没有对应文字，请核对空格或缺漏",
                        "NORMAL",
                        region,
                    )
    except (ImportError, OSError, RuntimeError, IndexError, ValueError, TypeError):
        out.issue(
            "TABLE_STRUCTURE", "表格结构需要人工核查，已保留逐行原文", "NORMAL", region
        )
    finally:
        logging.disable(original)
    units.sort(key=lambda u: (u["location"]["y"], u["location"]["x"]))
