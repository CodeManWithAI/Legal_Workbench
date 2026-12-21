"""只读合成音样本，测量本机真实语音链路。"""

import ctypes
import json
import os
import sys
import time

from media import TOOLS, Media
from run import parse, probe


def reject_remote(event, _args):
    if event in {"socket.connect", "socket.getaddrinfo", "urllib.Request"}:
        raise AssertionError("禁止测试进程发起网络连接")


def peak_mib():
    if os.name != "nt":
        return None

    # PROCESS_MEMORY_COUNTERS 的头两个 DWORD 分别是 cb 和 PageFaultCount。
    class Memory(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_uint32),
            ("faults", ctypes.c_uint32),
            ("peak", ctypes.c_size_t),
            ("rest", ctypes.c_size_t * 7),
        ]

    memory = Memory()
    memory.size = ctypes.sizeof(memory)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(-1), ctypes.byref(memory), memory.size
    ):
        return None
    return round(memory.peak / (1024**2), 2)


if __name__ == "__main__":
    sys.addaudithook(reject_remote)
    started = time.perf_counter()
    cpu_start = time.process_time()
    media = Media.inspect(TOOLS / "fixtures/turns.wav")
    plan = probe(media)
    planning = time.perf_counter() - started
    measurements = []
    for name in plan["parts"]:
        before = time.perf_counter()
        data = parse(media, name)
        unit = data["units"][0]
        loc = unit["location"]
        measurements.append(
            {
                "seconds": round(time.perf_counter() - before, 3),
                "range": [loc["start_ms"], loc["end_ms"]],
                "speaker": loc["speaker"],
                "language": unit["quality"]["language"],
                "chars": len(unit["text"]),
            }
        )
    print(
        json.dumps(
            {
                "duration_ms": media.duration,
                "planning_seconds": round(planning, 3),
                "elapsed_seconds": round(time.perf_counter() - started, 3),
                "cpu_seconds": round(time.process_time() - cpu_start, 3),
                "peak_working_set_mib": peak_mib(),
                "parts": measurements,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
