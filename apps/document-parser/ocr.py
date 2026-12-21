"""PP-OCRv4 ONNX on local CPU. No network bootstrap or external URLs."""

from __future__ import annotations

import math
from functools import lru_cache

import cv2
import numpy as np
from protocol import Rejected, overlap, rectangle


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR

    cv2.setNumThreads(2)
    return RapidOCR(
        intra_op_num_threads=2,
        inter_op_num_threads=1,
        text_score=0.25,
        det_limit_side_len=1100,
        det_limit_type="max",
        max_side_len=2200,
    )


def prepare(bgr):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    sharp = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    steps = []
    contours = cv2.Canny(gray, 60, 160)
    lines = cv2.HoughLinesP(
        contours, 1, np.pi / 360, 60, minLineLength=max(35, w // 8), maxLineGap=20
    )
    angles = []
    if lines is not None:
        for x, y, r, t in lines[:, 0]:
            angle = math.degrees(math.atan2(int(t - y), int(r - x)))
            if abs(angle) < 14:
                angles.append(angle)
    angle = float(np.median(angles)) if len(angles) > 2 else 0.0
    if abs(angle) < 0.7:
        angle = 0.0
    transform = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    if np.std(gray) < 25 and 50 < np.mean(gray) < 225:
        background = cv2.GaussianBlur(gray, (0, 0), 15)
        normalized = cv2.divide(cv2.medianBlur(gray, 3), background, scale=245)
        normalized = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(
            normalized
        )
        bgr = cv2.cvtColor(normalized, cv2.COLOR_GRAY2BGR)
        steps.extend(["denoise", "shadow", "contrast"])
    if angle:
        # Expand the target instead of cropping corners when deskewing.
        c, s = abs(transform[0, 0]), abs(transform[0, 1])
        nw, nh = math.ceil(w * c + h * s), math.ceil(h * c + w * s)
        transform[:, 2] += ((nw - w) / 2, (nh - h) / 2)
        bgr = cv2.warpAffine(bgr, transform, (nw, nh), borderValue=(255, 255, 255))
        steps.append("deskew")
    return (
        bgr,
        cv2.invertAffineTransform(transform),
        {"sharpness": round(sharp, 3), "steps": steps, "transform": transform.tolist()},
    )


def tiles(size):
    if size <= 2000:
        return [0]
    count = math.ceil((size - 2000) / 1800)
    return [round(i * (size - 2000) / count) for i in range(count + 1)]


def handwriting_hint(prepared, polygon, text):
    """Choose a second reading for possible pen entries. Never assert writing identity."""
    if any(term in text for term in ("手写", "签字", "签名", "签章", "签收人")):
        return True
    x, y, w, h = cv2.boundingRect(np.asarray(polygon, np.float32))
    ink = prepared[max(0, y) : y + h, max(0, x) : x + w]
    if not ink.size:
        return False
    b, g, r = cv2.split(ink.astype(np.int16))
    pen = (b - r > 65) & (b - g > 38) & (r < 135)
    return 0.025 < float(np.mean(pen)) < 0.55


def read_image(img, region, out):
    detect = engine()
    width, height = img.size
    units = []
    tiles_x, tiles_y = tiles(width), tiles(height)
    if len(tiles_x) * len(tiles_y) > 100:
        raise Rejected("图片过长，请拆分并保留原件")
    for top in tiles_y:
        for left in tiles_x:
            crop = img.crop(
                (left, top, min(left + 2000, width), min(top + 2000, height))
            )
            bgr = cv2.cvtColor(np.asarray(crop), cv2.COLOR_RGB2BGR)
            prepared, inverse, meta = prepare(bgr)
            rows, _ = detect(prepared)
            existing = len(units)
            if not rows:
                continue
            for polygon, text, score in rows:
                if not text.strip() or not math.isfinite(float(score)):
                    continue
                pts = cv2.transform(np.array([polygon], np.float64), inverse)[0]
                pts[:, 0] = np.clip(pts[:, 0], 0, crop.width)
                pts[:, 1] = np.clip(pts[:, 1], 0, crop.height)
                pts = (pts + (left, top)) / (width, height)
                pts = pts * (region["w"], region["h"]) + (region["x"], region["y"])
                if np.any(np.ptp(pts, axis=0) <= 0):
                    continue
                loc = rectangle(
                    region["page"], (*pts.min(axis=0), *pts.max(axis=0)), 1, 1
                )
                duplicate = next(
                    (u for u in units[:existing] if overlap(loc, u["location"]) > 0.72),
                    None,
                )
                if duplicate:
                    if duplicate["text"] != text:
                        out.issue(
                            "TILE_CONFLICT",
                            "长图交界处识别不一致，请核对原图",
                            "SERIOUS",
                            loc,
                        )
                    if duplicate["quality"]["confidence"] >= float(score):
                        continue
                quality = dict(
                    method="OCR",
                    confidence=round(float(score), 6),
                    engine="PP-OCRv4",
                    inverse=inverse.tolist(),
                    tile=[left, top],
                    **meta,
                )
                hand = handwriting_hint(prepared, polygon, text)
                if score < 0.88 or hand:
                    # A second crop pass can reveal ambiguity. Never silently replace the first reading.
                    quality["script"] = "handwriting_candidate" if hand else "uncertain"
                    sx, sy = pts.min(axis=0)
                    rx, ry = pts.max(axis=0)
                    x, y = (
                        (sx - region["x"]) / region["w"],
                        (sy - region["y"]) / region["h"],
                    )
                    r, t = (
                        (rx - region["x"]) / region["w"],
                        (ry - region["y"]) / region["h"],
                    )
                    roi = img.crop(
                        (
                            max(0, math.floor(x * width) - 4),
                            max(0, math.floor(y * height) - 4),
                            min(width, math.ceil(r * width) + 4),
                            min(height, math.ceil(t * height) + 4),
                        )
                    )
                    gray = cv2.cvtColor(np.asarray(roi), cv2.COLOR_RGB2GRAY)
                    enh = (
                        cv2.adaptiveThreshold(
                            gray,
                            255,
                            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                            cv2.THRESH_BINARY,
                            21,
                            8,
                        )
                        if hand
                        else cv2.equalizeHist(gray)
                    )
                    enhanced, _ = detect(
                        cv2.cvtColor(enh, cv2.COLOR_GRAY2BGR), use_det=False
                    )
                    if enhanced:
                        quality["second_reading"] = str(enhanced[0][0])
                    out.issue(
                        "HANDWRITING_CHECK" if hand else "OCR_UNCERTAIN",
                        "此处可能包含手写内容，请核对原件"
                        if hand
                        else "字迹识别不稳，请对照原件核实",
                        "SERIOUS",
                        loc,
                    )
                if meta["sharpness"] < 20:
                    out.issue("BLUR", "清晰度偏低，请核对文字", "NORMAL", loc)
                unit = {
                    "kind": "OCR",
                    "text": text,
                    "location": loc,
                    "quality": quality,
                }
                if duplicate:
                    duplicate.update(unit)
                else:
                    units.append(unit)
    units.sort(key=lambda u: (u["location"]["y"], u["location"]["x"]))
    return units
