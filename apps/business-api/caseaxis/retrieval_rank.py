"""中文相邻字词、原文明确记载的条件、版本级 RRF 和本地特征重排。"""

import re
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal, InvalidOperation
from math import log
from time import monotonic

from .organization import check
from .retrieval_vector import Store, embed

MONEY = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*(亿|万)?(?:元|块)|(?<![\d.])(\d+(?:\.\d+)?)\s*(万|亿)"
)
DATE = re.compile(r"(?<!\d)(\d{4})[-年/.](\d{1,2})[-月/.](\d{1,2})日?(?!\d)")
EVENTS = {
    "交付": (
        "交付",
        "出借",
        "汇款",
        "转账",
        "转入",
        "收到",
        "打款",
        "付款",
        "支付",
        "交款",
        "入账",
        "未交",
        "未付",
        "未收",
        "余款",
    ),
    "借贷": ("借款", "借条", "借据", "借钱", "本金", "借贷"),
    "还款": ("归还", "还款", "偿还", "清偿", "归还本金"),
}
NEGATIVE = re.compile("未|没有|并非|不曾|否认|尚欠|拒绝|退回|不足|撤销|冲正")


def windows(value):
    for start in range(0, len(value), 336):
        part = value[start : start + 400]
        if part.strip():
            yield start, part
        if start + 400 >= len(value):
            break


def normalize(value):
    return unicodedata.normalize("NFKC", value).lower()


def terms(value):
    tokens = []
    for word in re.findall(r"[\u3400-\u9fff]+|[a-z]+|\d+(?:\.\d+)?", normalize(value)):
        if word[0] >= "\u3400":
            tokens.extend(word[i : i + 2] for i in range(max(1, len(word) - 1)))
            tokens.extend(c for c in word if c in "款钱借还付欠单")
        else:
            tokens.append(word)
    return tokens


def fields(value):
    s = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", normalize(value))
    amounts = {
        Decimal(a or c) * {"万": 10000, "亿": 100000000, None: 1}[b or d]
        for a, b, c, d in (m.groups() for m in MONEY.finditer(s))
    }
    days = set()
    for parts in DATE.findall(s):
        try:
            days.add(date(*map(int, parts)))
        except ValueError:
            continue
    events = {k for k, words in EVENTS.items() if any(w in s for w in words)}
    return amounts, days, events


def criteria(body):
    check(set(body) <= {"q", "filters"})
    q = body.get("q")
    f = body.get("filters", {})
    check(isinstance(q, str) and 0 < len(q.strip()) <= 256)
    check(isinstance(f, dict) and set(f) <= {"person", "event", "min", "max", "from", "to"})
    check(all(isinstance(x, str) and 0 < len(x.strip()) <= 64 for x in f.values()))
    try:
        lo, hi = (Decimal(f.get(k, v)) for k, v in (("min", "0"), ("max", "1e20")))
        check(lo.is_finite() and hi.is_finite() and 0 <= lo <= hi <= Decimal("1e20"))
        first, last = (
            date.fromisoformat(f.get(k, v))
            for k, v in (("from", "0001-01-01"), ("to", "9999-12-31"))
        )
        check(first <= last)
    except (ValueError, InvalidOperation):
        check(False)

    def accept(value):
        amounts, days, _ = fields(value)
        return (
            all(normalize(f.get(k, "").strip()) in normalize(value) for k in ("person", "event"))
            and (not {"min", "max"}.intersection(f) or any(lo <= n <= hi for n in amounts))
            and (not {"from", "to"}.intersection(f) or any(first <= d <= last for d in days))
        )

    return q.strip(), accept


def bm25(query, corpus):
    if not corpus:
        return {}
    counts = {k: Counter(v) for k, v in corpus.items() if isinstance(v, list)}
    mean = sum(len(v) if isinstance(v, list) else v for v in corpus.values()) / len(corpus) or 1
    result = Counter()
    for t in set(terms(query)):
        matches = [k for k, row in counts.items() if t in row]
        weight = log((len(corpus) + 1) / (len(matches) + 0.5))
        for k in matches:
            tf = counts[k][t]
            result[k] += weight * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(corpus[k]) / mean))
    return result


def structured(query, quotes):
    target = fields(query)
    if not any(target):
        return None
    result = {}
    for k, value in quotes.items():
        amount, day, event = [len(x & y) for x, y in zip(target, fields(value), strict=True)]
        if amount + day + event:
            result[k] = amount * 4 + day * 2 + event
    return result


def semantic(query, keys, name):
    if not keys:
        return {}
    if any(not m for m in keys.values()):
        raise ValueError("INDEX_PENDING")
    version, vectors = embed([query])
    if set(keys.values()) != {version}:
        raise ValueError("MODEL_CHANGED")
    return Store(name).search(vectors[0], list(keys))


def rerank(q, rows, quotes):
    """固定特征独立打分，融合名次只用于平分。"""
    tokens = set(terms(q))

    def relevance(row):
        quote = normalize(quotes[row["id"]])
        coverage = len(tokens.intersection(terms(quote))) / max(len(tokens), 1)
        return (normalize(q) in quote) + coverage + 0.15 * len(row["ranks"]) + 0.1 * row["reverse"]

    return sorted(rows, key=relevance, reverse=True)


def rank(q, quotes, index, name):
    started = monotonic()
    corpus = {key: tok for key, (_, tok, _) in index.items()}
    models = {key: model for key, (_, _, model) in index.items()}
    paths = {}
    combined = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {
            "semantic": pool.submit(semantic, q, models, name),
            "keyword": pool.submit(bm25, q, corpus),
            "structured": pool.submit(structured, q, quotes),
        }
        for path, job in jobs.items():
            try:
                scores = job.result()
            except Exception as exc:  # noqa: BLE001 单路故障保留其余路径
                paths[path] = {
                    "MODEL_CHANGED": "模型已变更，请补建",
                    "INDEX_PENDING": "向量未就绪",
                }.get(str(exc), "受阻")
                continue
            if scores is None:
                paths[path] = "不适用"
                continue
            paths[path] = "有命中" if scores else "无命中"
            for i, key in enumerate(sorted(scores, key=lambda k: (-scores[k], k)), 1):
                uid = key if path == "structured" else index[key][0]
                combined.setdefault(uid, {}).setdefault(path, i)
    rows = [
        {
            "id": k,
            "ranks": r,
            "rrf": sum(1 / (60 + i) for i in r.values()),
            "reverse": bool(NEGATIVE.search(quotes[k])),
        }
        for k, r in combined.items()
    ]
    rows.sort(key=lambda r: (-r["rrf"], r["id"]))
    for i, row in enumerate(rows, 1):
        row["fusion"] = i
    try:
        ordered = rerank(q, rows, quotes)
        state = "本地特征重排" if rows else "不适用"
    except Exception:  # noqa: BLE001 回退融合次序
        ordered, state = rows, "未重排"
    for i, row in enumerate(ordered, 1):
        row["rank"] = i
    return {
        "rows": ordered,
        "paths": paths,
        "rerank": state,
        "algorithm": "rrf60-features-v1",
        "elapsed_ms": round((monotonic() - started) * 1000),
    }
