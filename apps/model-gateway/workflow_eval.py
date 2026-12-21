"""EW-H 固定样本评测。默认只读，只有指定的合成测试可以再预占一次。"""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from time import monotonic

from gateway import semantic as sem
from gateway.policy import Refused
from gateway.workflow_samples import SAMPLES

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / ".local" / "ew-h-20261221.sqlite"
SAMPLE_DIGEST = "509c248562759e38d390ecdb25144d39cc1b2fd344a72cac20c7aa2adf3cb2a9"
LIMIT = 2_000_000  # 微元。首轮、定位失败和回归共享一份上限。
PROMPT_DIGEST = "dd8eed4736eedd42bdce56def46176428e60f9f0a3fd9333be9132c4dbd9751f"


def groups():
    corpus = json.dumps(SAMPLES, ensure_ascii=False, separators=(",", ":")).encode()
    if hashlib.sha256(corpus).hexdigest() != SAMPLE_DIGEST:
        raise Refused("UNREGISTERED_CORPUS")
    if (
        sem.PROMPT_VERSION != "evidence-2"
        or hashlib.sha256(sem.PROMPT.encode()).hexdigest() != PROMPT_DIGEST
    ):
        raise Refused("UNREGISTERED_PROMPT")
    return [[line for line, _ in SAMPLES[n : n + 5]] for n in range(0, 30, 5)]


def micro(value):
    qty = Decimal(value) * 1_000_000
    if not qty.is_finite() or qty < 0 or qty != int(qty):
        raise Refused("INVALID_COST")
    return int(qty)


def reserve(db, slot, cap):
    """先落盘再发送。失败未核清时保留整笔预占，禁止按重启次数追加调用。"""
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT slot,held,paid,receipt FROM calls ORDER BY slot").fetchall()
        if [r[0] for r in rows[:7]] != list(range(7)) or not 7 <= slot <= 12:
            raise Refused("MISSING_ORIGINAL")
        used = 0
        found = False
        for number, held, paid, receipt in rows:
            if paid is None or not receipt:
                raise Refused("PENDING")
            if (
                type(paid) is not int
                or type(held) is not int
                or not 0 <= paid <= held
                or micro(json.loads(receipt)["cost"]) != paid
            ):
                raise Refused("INVALID_LEDGER")
            if number == slot:
                found = True
            used += paid
        if found:
            return False
        if used + micro(cap) > LIMIT:
            raise Refused("BUDGET")
        db.execute("INSERT INTO calls(slot,held) VALUES (?,?)", (slot, micro(cap)))
    return True


def measure(db, slot):
    if not 7 <= slot <= 12:
        raise Refused("INVALID_SLOT")
    lines = groups()[slot - 7]
    cap = sem.upper(sem.prepare(lines))
    if not reserve(db, slot, cap):
        print("已存在，复用", slot, flush=True)
        return
    t = monotonic()
    result = sem.analyze(lines, cap)
    result["elapsed_ms"] = round((monotonic() - t) * 1000)
    paid = micro(result["cost"])
    if paid > micro(cap):
        raise Refused("INVALID_COST")
    with db:
        changed = db.execute(
            "UPDATE calls SET paid=?, receipt=? WHERE slot=? AND paid IS NULL",
            (paid, json.dumps(result, ensure_ascii=False), slot),
        ).rowcount
        if changed != 1:
            raise Refused("INVALID_LEDGER")
    print(
        "已记录",
        slot,
        "费用",
        result["cost"],
        "有效建议",
        len(result["items"]),
        "拒绝码",
        result["rejected"],
        flush=True,
    )


def run(send=False):
    corpus = groups()
    planned = list(enumerate(corpus, 7))
    print(
        "EW-H，预占上限",
        sum(sem.upper(sem.prepare(group)) for _, group in planned),
        "元",
        flush=True,
    )
    if not send:
        return
    sem.config()
    with closing(sqlite3.connect(LEDGER.as_uri() + "?mode=rw", uri=True, timeout=20)) as db:
        db.execute("PRAGMA synchronous=FULL")
        for slot, _ in planned:
            measure(db, slot)
        print("累计已结", db.execute("SELECT sum(paid) FROM calls").fetchone()[0], "微元")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--report"]:
            from workflow_score import report

            report(LEDGER, groups())
        else:
            run(sys.argv[1:] == ["--regression-approved-synthetic-30"])
    except Refused as err:
        print("STOP", str(err))
        sys.exit(1)
    except Exception as err:  # noqa: BLE001 仅回显异常类名，不暴露上游异常正文
        print("STOP", type(err).__name__)
        sys.exit(2)
