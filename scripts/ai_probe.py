"""本机一次性连通性验收。业务端单独管理批次，网关仅经管道获取单次许可。"""

import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from decimal import Decimal
from threading import Timer
from uuid import uuid4

from caseaxis.runtime import ROOT, Runtime, database
from sqlalchemy import text

from database.migrate import migrate

GATEWAY = ROOT / "apps/model-gateway"
PYTHON = GATEWAY / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if os.name == "nt" and not (GATEWAY / ".venv/Lib/site-packages/PIL/Image.py").is_file():
    # 主环境尚在同步 CUDA 时，可用本机已安装的独立 CPU 网关环境做协议核验。
    PYTHON = ROOT / ".local/gateway-cpu/Scripts/python.exe"
# 仅引入无 IO 的路由与费率表。凭据解析、供应商和传输模块只由隔离的子进程加载。
sys.path.insert(0, str(GATEWAY))
from gateway import policy, pricing

sys.path.pop(0)

BATCH = policy.PROBE_BATCH
CAPS = policy.PROBE_CAPABILITIES
DB_NAME = "caseaxis_test_ai_probe"
LOCKS = ROOT / ".local" / BATCH
MAX_CNY = policy.BATCH_LIMIT
SESSION_LOCK = 51220261220
LEDGER_LOCK = 51220261221


@contextmanager
def open_batch(*, create=False):
    """只在明确启用时初始化固定的隔离库。并发启动者不能接管本次运行。"""
    if DB_NAME != "caseaxis_test_ai_probe":
        raise ValueError
    manager = database("postgres", admin=True)
    rt = None
    try:
        with manager.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            if not conn.scalar(
                text("SELECT pg_try_advisory_lock(:k)"), {"k": SESSION_LOCK}
            ):
                raise ValueError
            exists = conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": DB_NAME}
            )
            if not exists and not create:
                if LOCKS.exists() and any(LOCKS.iterdir()):
                    raise ValueError
                yield None
                return
            if create:
                if not exists:
                    if LOCKS.exists() and any(LOCKS.iterdir()):
                        raise ValueError
                    conn.execute(text('CREATE DATABASE "caseaxis_test_ai_probe"'))
                admin = database(DB_NAME, admin=True)
                try:
                    with admin.begin() as db:
                        db.execute(
                            text(
                                "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                                "GRANT SELECT ON TABLES TO caseaxis_app"
                            )
                        )
                finally:
                    admin.dispose()
                migrate(DB_NAME)
            rt = Runtime(DB_NAME)
            yield ProbeLedger(rt)
    finally:
        if rt:
            rt.db.dispose()
            rt.cache.close()
        manager.dispose()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
        raise ValueError
    return value


def _code(value):
    if value is not None and (
        not isinstance(value, str) or not re.fullmatch(r"[A-Z0-9_]{1,60}", value)
    ):
        raise ValueError
    return value


def _receipt(row, result):
    """只接受已登记字段，业务端按同一版本费率从用量复算，拒收混入正文的回执。"""
    cap = row["capability"]
    status = result["status"]
    if (
        result["outcome"] != "cloud"
        or result["capability"] != cap
        or result["model"] != row["model"]
        or result["call_id"] != str(row["call_id"])
        or result["sample_id"] != policy.SAMPLE_VERSION + "-" + cap
        or status not in ("pending", "ok", "failed", "blocked")
        or type(result["elapsed_ms"]) is not int
        or not 0 <= result["elapsed_ms"] <= 300_000
    ):
        raise ValueError
    kept = {
        "environment": policy.DEPLOYMENT,
        "rate_version": pricing.RATE_DAY.isoformat(),
        "sample_id": result["sample_id"],
        "elapsed_ms": result["elapsed_ms"],
        "error_code": _code(result["error_code"]),
    }
    if result.get("request_id"):
        kept["request_id"] = _id(result["request_id"])
    if cap == "asr":
        old = row["receipt"]
        task = old.get("provider_task_id")
        if result.get("provider_task_id") != task:
            raise ValueError
        if task:
            kept["provider_task_id"] = _id(task)
        if old.get("request_id"):
            kept["request_id"] = _id(old["request_id"])
        count = result.get("poll_count", 0)
        if type(count) is not int or not 0 <= count <= 12:
            raise ValueError
        kept["poll_count"] = count
    if status == "ok":
        versions = {row["model"]}
        if cap == "ocr":
            versions.update(("qwen-vl-ocr-2025-11-20", "qwen-vl-ocr-2024-10-28"))
        if (
            not kept.get("request_id")
            or kept["error_code"]
            or result.get("model_version") not in versions
        ):
            raise ValueError
        kept["model_version"] = result["model_version"]
    elif not kept["error_code"]:
        raise ValueError
    if status in ("pending", "blocked"):
        expected = None if status == "pending" else "0.000000"
        if (
            result["cost"] != expected
            or result["usage"]
            or (status == "blocked" and row["receipt"].get("provider_task_id"))
        ):
            raise ValueError
        return None if expected is None else Decimal(0), kept

    usage = result["usage"]
    fields = (
        {"seconds"}
        if cap == "asr"
        else {"input_tokens", "output_tokens", "cached_tokens"}
    )
    for field, count in {"ocr": {"pages": 1}, "rerank": {"documents": 3}}.get(
        cap, {}
    ).items():
        fields.add(field)
        if type(usage[field]) is not int or usage[field] != count:
            raise ValueError
    if set(usage) != fields:
        raise ValueError
    prices = pricing.estimate(cap, usage)
    cost = Decimal(prices["cost"])
    if (
        any(result.get(k) != v for k, v in prices.items())
        or not 0 <= cost <= row["upper_bound"]
    ):
        raise ValueError
    kept.update(prices, usage=usage)
    return cost, kept


class ProbeLedger:
    """一个独立测试账户。所有未确认调用持续按上界占额。"""

    def __init__(self, runtime):
        if runtime.db.url.database != DB_NAME or not DB_NAME.startswith(
            "caseaxis_test_"
        ):
            raise ValueError
        self.db = runtime.db

    @contextmanager
    def _tx(self):
        with self.db.begin() as conn:
            if conn.scalar(text("SELECT current_database()")) != DB_NAME:
                raise ValueError
            conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LEDGER_LOCK})
            yield conn

    @staticmethod
    def _rows(conn):
        entries = (
            conn.execute(
                text("SELECT * FROM ai_probe WHERE batch=:batch ORDER BY created_at"),
                {"batch": BATCH},
            )
            .mappings()
            .all()
        )
        # 数据库和本机文件有任一侧丢失都拒绝后续操作，不自动重建或返还额度。
        names = set(LOCKS.glob("*.lock")) if LOCKS.exists() else set()
        for row in entries:
            cap = row["capability"]
            if cap not in CAPS or row["model"] != policy.ROUTES[cap].model:
                raise ValueError
            path = LOCKS / (cap + ".lock")
            if path not in names or path.read_text("ascii") != str(row["call_id"]):
                raise ValueError
            names.remove(path)
        if names:
            raise ValueError
        return {row["capability"]: row for row in entries}

    def snapshot(self):
        with self._tx() as conn:
            return self._rows(conn)

    def reserve(self, model: str, capability: str, upper: Decimal) -> str:
        if (
            capability not in CAPS
            or model != policy.ROUTES[capability].model
            or upper != pricing.reserve_cny(capability)
        ):
            raise ValueError
        call_id = str(uuid4())
        with self._tx() as conn:
            rows = self._rows(conn)
            if (
                capability in rows
                or len(rows) >= 6
                or summary(rows)["remaining_cny"] < upper
            ):
                raise ValueError
            LOCKS.mkdir(parents=True, exist_ok=True)
            # 独占创建并先落盘。文件及数据库提交均成功后才向网关发回调用编号。
            with (LOCKS / (capability + ".lock")).open("x", encoding="ascii") as stream:
                stream.write(call_id)
                stream.flush()
                os.fsync(stream.fileno())
            conn.execute(
                text("""INSERT INTO ai_probe(batch,model,capability,call_id,upper_bound,outcome)
                        VALUES(:batch,:model,:cap,:id,:upper,'reserved')"""),
                {
                    "batch": BATCH,
                    "model": model,
                    "cap": capability,
                    "id": call_id,
                    "upper": upper,
                },
            )
        return call_id

    @staticmethod
    def _row(conn, call_id):
        for row in ProbeLedger._rows(conn).values():
            if str(row["call_id"]) == call_id:
                return row
        raise ValueError

    def checkpoint(self, call_id: str, task_id: str):
        with self._tx() as conn:
            row = self._row(conn, call_id)
            if row["capability"] != "asr" or row["outcome"] != "reserved":
                raise ValueError
            self._write(
                conn, call_id, "pending", None, {"provider_task_id": _id(task_id)}
            )

    def can_resume(self, call_id: str, task_id: str) -> bool:
        with self._tx() as conn:
            row = self._row(conn, call_id)
            return (
                row["capability"] == "asr"
                and row["outcome"] == "pending"
                and row["receipt"].get("provider_task_id") == _id(task_id)
            )

    @staticmethod
    def _write(conn, call_id, status, cost, receipt):
        conn.execute(
            text("""UPDATE ai_probe SET cost=:cost, outcome=:status, receipt=CAST(:receipt AS jsonb)
                    WHERE batch=:batch AND call_id=:id"""),
            {
                "cost": cost,
                "status": status,
                "receipt": json.dumps(receipt),
                "batch": BATCH,
                "id": call_id,
            },
        )

    def settle(self, call_id: str, result: dict):
        with self._tx() as conn:
            row = self._row(conn, call_id)
            cost, receipt = _receipt(row, result)
            if row["outcome"] not in ("reserved", "pending"):
                if (
                    row["cost"] == cost
                    and row["outcome"] == result["status"]
                    and row["receipt"] == receipt
                ):
                    return
                raise ValueError
            self._write(conn, call_id, result["status"], cost, receipt)


def summary(rows):
    settled, pending, reserved = Decimal(0), Decimal(0), Decimal(0)
    details = []
    for row in rows.values():
        if row["cost"] is not None:
            settled += row["cost"]
        elif row["outcome"] == "reserved":
            reserved += row["upper_bound"]
        else:
            pending += row["upper_bound"]
        details.append(dict(row))
    return {
        "batch": BATCH,
        "limit_cny": MAX_CNY,
        "used_slots": len(rows),
        "max_slots": 6,
        "estimated_cny": settled,
        "reserved_cny": reserved,
        "pending_cny": pending,
        "remaining_cny": MAX_CNY - settled - pending - reserved,
        "receipts": details,
    }


def _env():
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "HOMEDRIVE",
        "HOMEPATH",
        "PROGRAMFILES",
        "SYSTEMDRIVE",
        "COMSPEC",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def _rpc(ledger, request, reader, writer):
    """发送一次启动指令，严格按当前调用的范围处理子进程申请。"""

    def send(message):
        writer.write(json.dumps(message, allow_nan=False) + "\n")
        writer.flush()

    send(request)
    diagnostic = request == ["diagnostics"]
    cap = None if diagnostic else request[1]
    resume = None if diagnostic else request[3]
    issued = None
    for _ in range(5):
        line = reader.readline(8193)
        if len(line) > 8192 or not line.endswith("\n"):
            raise ValueError
        op, *args = json.loads(line)
        if op == "done":
            (result,) = args
            if diagnostic:
                return result
            if result["capability"] != cap or result.get("call_id") != issued:
                raise ValueError
            return _code(result["error_code"])
        if diagnostic:
            raise ValueError
        try:
            if op == "reserve" and issued is None and not resume and args[1] == cap:
                issued = ledger.reserve(args[0], cap, Decimal(args[2]))
                value = issued
            elif (
                op == "can_resume"
                and issued is None
                and cap == "asr"
                and args == resume
            ):
                value = ledger.can_resume(*args)
                if value:
                    issued = args[0]
            elif (
                issued
                and args[0] == issued
                and op == "checkpoint"
                and cap == "asr"
                and not resume
            ):
                value = ledger.checkpoint(*args)
            elif issued and args[0] == issued and op == "settle":
                value = ledger.settle(*args)
            else:
                raise ValueError
        except ValueError:
            send(["denied"])
        else:
            send(["accepted", value])
    raise ValueError


def _invoke(ledger, request):
    with subprocess.Popen(
        [str(PYTHON), "-B", "-s", "-X", "utf8", "-m", "gateway.probe_worker"],
        cwd=GATEWAY,
        env=_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf8",
        close_fds=True,
    ) as worker:
        timer = Timer(210, worker.kill)
        timer.start()
        try:
            result = _rpc(ledger, request, worker.stdout, worker.stdin)
            if worker.wait(timeout=5):
                raise ValueError
            return result
        finally:
            timer.cancel()
            if worker.poll() is None:
                worker.kill()


def run_batch(ledger, confirmation):
    if confirmation != policy.PROBE_CONFIRM:
        raise ValueError
    errors = {}
    for cap in CAPS:
        old = ledger.snapshot().get(cap)
        resume = None
        if old:
            task = old["receipt"].get("provider_task_id")
            if cap != "asr" or old["outcome"] != "pending" or not task:
                continue
            resume = [str(old["call_id"]), _id(task)]
        code = _invoke(ledger, ["probe", cap, confirmation, resume])
        if code:
            errors[cap] = code
            if code in (
                "LEDGER_PENDING",
                "BATCH_OR_BUDGET_DENIED",
                "USAGE_OUTSIDE_RESERVATION",
            ):
                break
    return errors


def main(args):
    execute = args == ["probe", "-Approval", policy.PROBE_CONFIRM]
    if not execute and args != ["usage"]:
        print("未执行。仅接受 usage 或经过明确批准的本机探测命令。")
        return 2
    try:
        with open_batch(create=execute) as ledger:
            errors = run_batch(ledger, args[2]) if execute else {}
            rows = ledger.snapshot() if ledger else {}
            report = summary(rows)
            report["errors"] = errors
            if PYTHON.is_file():
                info = _invoke(None, ["diagnostics"])
                for cap, row in rows.items():
                    info[cap]["cloud"] = row["outcome"]
                if "L0" in rows and info["L2"]["configured"]:
                    info["L2"]["shared_connectivity"] = "L0"
                report["capabilities"] = info
            else:
                report["diagnostics"] = "GATEWAY_UNAVAILABLE"
            print(json.dumps(report, ensure_ascii=False, default=str, indent=2))
            if execute and (
                errors
                or any(not rows.get(c) or rows[c]["outcome"] != "ok" for c in CAPS)
            ):
                return 1
            return 0
    except Exception:  # noqa: BLE001 - 不输出数据库或供应商异常中的敏感内容。
        print(
            "探测未完成。请核对数据库、网关环境、批次锁和运行中的命令。已保留全部预占。"
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
