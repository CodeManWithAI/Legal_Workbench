"""PRD §21.1/21.5 小样本评测。仅自动输出参与评分，报告不打印原文。"""

import argparse
import base64
import hashlib
import json
import math
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANSWERS = ROOT / "tests/parsing_samples/answers.json"
FIELDS = ("table", "people", "events", "facts")
TYPES = {"PERSON": "people", "ORG": "people", "EVENT": "events", "ASSERTION": "facts"}
KEYS = ("DATE", "MESSAGE", "AMOUNT")


def raw(row):
    body = row["body"]
    if not isinstance(body, str):
        body = json.dumps(
            body, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        )
    return body.encode("utf-8")


def select(manifest, split):
    if split not in ("development", "evaluation"):
        raise ValueError("未知数据集")
    seen = set()
    cases = {}
    rows = []
    for row in manifest["samples"]:
        if row["split"] not in ("development", "evaluation"):
            raise ValueError("未知数据集")
        if cases.setdefault(row["case"], row["split"]) != row["split"]:
            raise ValueError("同案不得跨集")
        if "body" in row and hashlib.sha256(raw(row)).hexdigest() != row["sha256"]:
            raise ValueError("原件摘要变化")
        for key in ("id", "sha256", "family"):
            if not row[key] or (key, row[key]) in seen:
                raise ValueError("重复编号、副本或同一来源衍生件")
            seen.add((key, row[key]))
        if not row["expected"].get("parts"):
            raise ValueError("缺少必需分片答案")
        if row["split"] == split:
            rows.append(row)
    return rows


def distance(a, b):
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(
                min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (x != y))
            )
        previous = current
    return previous[-1]


def speaker_score(expected, predicted):
    """按单份录音找最大的一一匹配时长，不同文件的匿名编号不共享。"""
    for spans in (expected, predicted):
        previous = 0
        for start, end, label in spans:
            if not isinstance(label, str) or not previous <= start < end:
                raise ValueError("交叠和无声需要单列为互斥区间")
            previous = end
    weights = defaultdict(Counter)
    durations = Counter()
    for start, end, label in expected:
        if label in ("silence", "overlap"):
            durations[label] += end - start
            continue
        durations["speech"] += end - start
        for a, b, name in predicted:
            if name not in ("unknown", "silence", "overlap"):
                weights[label][name] += max(0, min(end, b) - max(start, a))
    labels = list(weights)
    if len(labels) > 12:
        raise ValueError("精确配对上限为每份录音 12 位标注说话人")
    names = {name for row in weights.values() for name in row}
    # 按预测标签逐步更新已分配的标注人集合，只保留得分最高的排列。
    states = {0: 0}
    for name in names:
        for mask, value in list(states.items()):
            for i, label in enumerate(labels):
                if mask & (1 << i):
                    continue
                new = mask | (1 << i)
                states[new] = max(states.get(new, 0), value + weights[label][name])
    return max(states.values()), durations


def items(records):
    return Counter(tuple(record) for record in records)


def evaluate(manifest, predictions, split="evaluation"):
    rows = select(manifest, split)
    if set(predictions) - {r["id"] for r in rows}:
        raise ValueError("含未登记或非目标数据集的输出")
    counts = defaultdict(Counter)
    issues, untested = [], []
    kinds, sources, missing, distinct = Counter(), Counter(), Counter(), Counter()
    durations = Counter()
    latency = defaultdict(list)

    def tally(name, n, total):
        counts[name]["numerator"] += n
        counts[name]["denominator"] += total

    for row in rows:
        sid, expected = row["id"], row["expected"]
        candidate = predictions.get(sid, {})
        origin = candidate.get("source", "not_run")
        if origin == "automatic" and candidate.get("sha256") != row["sha256"]:
            raise ValueError("输出与冻结原件不匹配")
        sources[origin] += 1
        kinds[row["format"]] += 1
        if origin != "automatic":
            untested.append(sid)
        pred = candidate if origin == "automatic" else {}
        ok = set(expected["parts"]).issubset(pred.get("parts", [])) and not pred.get(
            "failed"
        )
        tally("parse_success", int(ok), 1)
        if not ok:
            issues.append([sid, "unfinished"])
        for measure, key in (("ocr_cer", "ocr"), ("asr_wer", "words")):
            if key in expected:
                if key == "words" and not all(
                    isinstance(x, list) for x in (expected[key], pred.get(key, []))
                ):
                    raise ValueError("语音评测需提供冻结分词结果")
                tally(
                    measure,
                    distance(expected[key], pred.get(key, [])),
                    len(expected[key]),
                )
        if "speakers" in expected:
            matched_ms, breakdown = speaker_score(
                expected["speakers"], pred.get("speakers", [])
            )
            durations.update(breakdown)
            tally("speaker_accuracy", matched_ms, breakdown["speech"])
        for field in FIELDS:
            if field in expected:
                gold, actual = items(expected[field]), items(pred.get(field, []))
                correct = (gold & actual).total()
                tally(field + "_precision", correct, actual.total())
                tally(field + "_recall", correct, gold.total())
        if "split_boundaries" in expected:
            tally(
                "split_accuracy",
                int(expected["split_boundaries"] == pred.get("split_boundaries")),
                1,
            )
        for anchor, allowed in expected.get("anchors", {}).items():
            actual = pred.get("anchors", {}).get(anchor)
            success = actual is not None and actual in allowed
            tally("replay_success", int(success), 1)
            if not success:
                issues.append([sid, "replay", anchor])
        needed, got = (
            items(expected.get("critical", [])),
            items(pred.get("critical", [])),
        )
        distinct.update(
            {k: sum(c for (_, kind, _), c in needed.items() if kind == k) for k in KEYS}
        )
        for (position, kind, value), n in (needed - got).items():
            missing[kind] += n
            if origin != "automatic":
                reason = origin
            elif any(other == kind and text == value for _, other, text in got):
                reason = "misplaced"
            else:
                reason = "wrong_or_missing"
            issues.append([sid, position, kind, reason])
        tally("critical_miss", (needed - got).total(), needed.total())
        for pos, kind in expected.get("illegible", []):
            guessed = any(k == kind and p == pos for p, k, _ in got)
            if guessed or [pos, kind] not in pred.get("review", []):
                issues.append([sid, pos, kind, "guessed" if guessed else "no_review"])
                missing["illegible"] += 1
        for field in ("index_seconds", "end_to_end_seconds", "pages"):
            if field in pred and (not math.isfinite(pred[field]) or pred[field] < 0):
                raise ValueError("invalid measurement")
        if "index_seconds" in pred:
            if not pred.get("pages", 0) > 0:
                raise ValueError("增量索引需明确页数")
            latency["index_per_100_pages"].append(
                100 * pred["index_seconds"] / pred["pages"]
            )
        if "end_to_end_seconds" in pred:
            latency["end_to_end"].append(pred["end_to_end_seconds"])

    metrics = {}
    for name in (
        "parse_success",
        "critical_miss",
        "ocr_cer",
        "asr_wer",
        "speaker_accuracy",
        "split_accuracy",
        "replay_success",
        *(f + suffix for f in FIELDS for suffix in ("_precision", "_recall")),
    ):
        n, d = counts[name]["numerator"], counts[name]["denominator"]
        metrics[name] = {"n": n, "d": d, "value": n / d if d else None}
    for name in ("index_per_100_pages", "end_to_end"):
        values = sorted(latency[name])
        metrics[name + "_p95_seconds"] = {
            "d": len(values),
            "value": values[math.ceil(0.95 * len(values)) - 1] if values else None,
        }
    minimums = {
        "parse_success": 0.99,
        "speaker_accuracy": 0.90,
        "table_precision": 0.92,
        "people_precision": 0.93,
        "events_precision": 0.90,
        "replay_success": 0.99,
        "split_accuracy": 0.95,
    }
    maximums = {
        "critical_miss": 0,
        "ocr_cer": 0.02,
        "asr_wer": 0.08,
        "index_per_100_pages_p95_seconds": 30,
    }
    absent = [name for name in (*minimums, *maximums) if not metrics[name]["d"]]
    unmet = [
        name
        for name, value in minimums.items()
        if name not in absent and metrics[name]["value"] < value
    ]
    unmet.extend(
        name
        for name, value in maximums.items()
        if name not in absent and metrics[name]["value"] > value
    )
    veto = bool(missing) or not distinct.total() or bool(untested)
    return {
        "version": manifest["version"],
        "split": split,
        "cases": len({r["case"] for r in rows}),
        "files": len(rows),
        "formats": kinds,
        "sources": sources,
        "critical_total": distinct,
        "critical_missed": missing,
        "speech_ms": durations,
        "metrics": metrics,
        "untested": untested,
        "issues": issues,
        "key_gate_blocked": veto,
        "unmeasured_targets": absent,
        "missed_targets": unmet,
        "quality_blocked": bool(veto or absent or unmet),
        "scope": manifest["scope"],
    }


def local(row):
    """实际执行随仓库提供的合成 TXT 和微信交换样本，其他格式通过外部结果清单评分。"""
    if row["format"] not in ("txt", "json"):
        raise ValueError("该样本需独立提供实际结果")
    request = {
        "ext": row["format"],
        "data": base64.b64encode(raw(row)).decode(),
        "part": "probe",
        "attachments": [],
    }
    proc = subprocess.run(
        [
            ROOT / ".local/parser-venv/Scripts/python.exe",
            "-I",
            ROOT / "apps/document-parser/run.py",
        ],
        input=json.dumps(request).encode(),
        capture_output=True,
        timeout=90,
        cwd=ROOT,
        check=True,
    )
    parsed = json.loads(proc.stdout)
    results = {
        "source": "automatic",
        "sha256": row["sha256"],
        "people": [],
        "events": [],
        "critical": [],
        "facts": [],
        "parts": ["probe"],
    }
    results["failed"] = bool(parsed["parts"]) or any(
        p["severity"] == "BLOCK" for p in parsed["issues"]
    )
    for unit in parsed["units"]:
        loc = unit["location"]
        if "message_id" in loc:
            key = f"message:{loc['message_id']}"
            results["critical"].append([key, "MESSAGE", unit["text"]])
        else:
            key = f"line:{loc['line']}"
        for c in unit["candidates"]:
            kind = c["kind"]
            if kind in KEYS or kind in TYPES:
                results[TYPES.get(kind, "critical")].append([key, kind, c["value"]])
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ANSWERS)
    parser.add_argument(
        "--split", choices=("development", "evaluation"), default="evaluation"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--predictions", type=Path)
    mode.add_argument("--run-local", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text("utf-8"))
    if args.run_local:
        outputs = {row["id"]: local(row) for row in select(manifest, args.split)}
    else:
        outputs = json.loads(args.predictions.read_text("utf-8"))
    print(
        json.dumps(
            evaluate(manifest, outputs, args.split), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
