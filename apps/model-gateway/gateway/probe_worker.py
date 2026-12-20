"""受控命令的短生命周期网关子进程。只使用匿名管道，不连接业务数据库。"""

import json
import sys
from decimal import Decimal

from .policy import PROBE_CAPABILITIES, PROBE_CONFIRM
from .probe import APPROVAL, diagnostics, probe, resume_asr


def _receive():
    line = sys.stdin.readline(8193)
    if not line.endswith("\n") or len(line) > 8192:
        raise ValueError
    return json.loads(line)


def _send(operation: str, *args):
    print(json.dumps([operation, *args], allow_nan=False), flush=True)


def _exchange(op: str, *args):
    _send(op, *args)
    reply = _receive()
    if reply[0] != "accepted":
        raise ValueError
    return reply[1]


class PipeLedger:
    def reserve(self, model: str, capability: str, upper: Decimal) -> str:
        return _exchange("reserve", model, capability, str(upper))

    def settle(self, call_id: str, result: dict):
        _exchange("settle", call_id, result)

    def checkpoint(self, call_id: str, task_id: str):
        _exchange("checkpoint", call_id, task_id)

    def can_resume(self, call_id: str, task_id: str) -> bool:
        return _exchange("can_resume", call_id, task_id)


def main() -> int:
    try:
        request = _receive()
        if request == ["diagnostics"]:
            _send("done", diagnostics())
            return 0
        action, cap, confirmation, resume = request
        if action != "probe" or confirmation != PROBE_CONFIRM or cap not in PROBE_CAPABILITIES:
            return 2
        if resume is None:
            result = probe(cap, PipeLedger(), approval=APPROVAL)
        elif cap == "asr":
            result = resume_asr(*resume, PipeLedger(), approval=APPROVAL)
        else:
            return 2
        _send("done", result)
        return 0
    except Exception:  # noqa: BLE001 - 不输出外部异常中的敏感内容。
        # 只向主进程报告运行失败。即使配置解析或 HTTPS 组件异常也不输出堆栈。
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
