"""同一终端启动前后端，退出时只回收本次子进程。"""

import os
import socket
import subprocess
import sys
from contextlib import contextmanager
from time import sleep

from caseaxis.runtime import CFG, ROOT


def wait_port(port, process=None):
    for _ in range(100):
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"端口 {port} 的服务已退出，请检查日志。")
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=1):
                return
        except OSError:
            sleep(0.2)
    raise RuntimeError(f"端口 {port} 未就绪")


def api_env(db, api):
    env = dict(os.environ, CASEAXIS_TEST_PORT=str(api), CASEAXIS_DB=db)
    if db == "caseaxis" and (ROOT / ".local/legal.enabled").is_file():
        env.setdefault("CASEAXIS_LEGAL_MCP", "enabled")
    if db == "caseaxis":
        from scripts.graph_stack import load_env

        env.update(load_env())
    return env


@contextmanager
def services(db="caseaxis", api=CFG["API_PORT"], web=CFG["WEB_PORT"]):
    env = api_env(db, api)
    processes = []
    try:
        processes.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "caseaxis.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(api),
                    "--no-access-log",
                    "--no-proxy-headers",
                ],
                cwd=ROOT,
                env=env,
            )
        )
        wait_port(api, processes[0])
        env = env.copy()
        env.pop("CASEAXIS_LEGAL_MCP", None)
        env.pop("CASEAXIS_NEO4J_PASSWORD", None)
        processes.append(
            subprocess.Popen(
                ["node", "node_modules/vite/bin/vite.js", "--port", str(web)],
                cwd=ROOT / "apps/web",
                env=env,
            )
        )
        yield processes
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    lab = sys.argv[1:] == ["--lab"]
    if sys.argv[1:] and not lab:
        raise SystemExit("无效的工作台启动参数")
    stop = ROOT / (".local/lab-stop.request" if lab else ".local/stop.request")
    stop.unlink(missing_ok=True)
    pid_file = ROOT / (".local/lab-serve.pid" if lab else ".local/serve.pid")
    try:
        target = services("caseaxis_test_ai_lab", 18186, 18187) if lab else services()
        with target as children:
            pid_file.write_text(str(os.getpid()), encoding="ascii")
            while all(p.poll() is None for p in children):
                if stop.exists():
                    stop.unlink()
                    raise SystemExit(0)
                sleep(1)
            raise SystemExit("服务已退出，请核对启动日志。")
    except KeyboardInterrupt:
        pass
    finally:
        if pid_file.exists() and pid_file.read_text(encoding="ascii") == str(
            os.getpid()
        ):
            pid_file.unlink()
