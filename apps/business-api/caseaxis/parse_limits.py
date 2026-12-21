"""Windows 桌面解析进程树的资源及临时目录管理。"""

import ctypes
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from .runtime import ROOT

SIZE = ctypes.c_size_t
UINT = ctypes.c_uint32
TICKS = ctypes.c_int64


class Limits(ctypes.Structure):
    _fields_ = [
        ("process_ticks", TICKS),
        ("job_ticks", TICKS),
        ("flags", UINT),
        ("ws_min", SIZE),
        ("ws_max", SIZE),
        ("processes", UINT),
        ("affinity", SIZE),
        ("priority", UINT),
        ("scheduling", UINT),
        ("io", TICKS * 6),
        ("process_bytes", SIZE),
        ("job_bytes", SIZE),
        ("peak_process", SIZE),
        ("peak_job", SIZE),
    ]


@contextmanager
def bounded(proc, timeout):
    """绑定后才写入单件字节。关闭句柄会结束所有派生进程。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    try:
        spec = Limits(
            job_ticks=int(timeout * 2 * 10_000_000),
            flags=0x2000 | 0x200 | 0x8 | 0x4,
            processes=12,
            job_bytes=3 * 1024**3,
        )
        if not handle.value or not kernel.SetInformationJobObject(
            handle, 9, ctypes.byref(spec), ctypes.sizeof(spec)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(handle, ctypes.c_void_p(int(proc._handle))):
            raise ctypes.WinError(ctypes.get_last_error())
        yield
    finally:
        if handle.value:
            kernel.CloseHandle(handle)
        if proc.poll() is None:
            proc.kill()


BASE = ROOT / ".local" / "parse-scratch"


def scratch(lease):
    path = BASE / str(UUID(str(lease)))
    if (
        BASE.is_junction()
        or BASE.is_symlink()
        or path.is_junction()
        or path.is_symlink()
        or path.resolve().parent != BASE.resolve()
    ):
        raise OSError("临时目录不可用")
    return path


def cleanup(rt):
    """只回收本库已结束的解析代次，其他测试库不受影响。"""
    if not BASE.is_dir() or BASE.is_junction() or BASE.is_symlink():
        return
    for path in BASE.iterdir():
        try:
            if (
                path != scratch(path.name)
                or not path.is_dir()
                or time.time() - path.stat().st_mtime < 300
            ):
                continue
            with rt.db.connect() as db:
                ended = db.scalar(
                    text("""SELECT EXISTS(SELECT 1 FROM work_attempt a
                   JOIN work_unit u ON a.unit_id=u.id JOIN parse_input p ON u.run_id=p.run_id
                   WHERE a.lease_id=:lease AND a.ended_at IS NOT NULL)"""),
                    {"lease": path.name},
                )
            if ended:
                shutil.rmtree(scratch(path.name))
        except (ValueError, OSError):
            continue


@contextmanager
def temporary(lease):
    folder = scratch(lease)
    folder.mkdir(parents=True, exist_ok=False)
    try:
        yield str(folder)
    finally:
        shutil.rmtree(scratch(lease), ignore_errors=True)


def size_allowed(directory):
    size = 0
    for path in Path(directory).rglob("*"):
        if path.is_symlink() or path.is_junction():
            return False
        if path.is_file():
            size += path.stat().st_size
        if size > 512 * 1024**2:
            return False
    return True
