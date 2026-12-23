"""只管理 AxisLab 已初始化的本机演练环境，不接受外部地址、库名或账号。"""

import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
DB = "caseaxis_test_agent_lab"
API, WEB, BRIDGE = 18480, 18443, 18484
PORTS = {
    "PG_PORT": 28432,
    "CACHE_PORT": 18379,
    "S3_PORT": 19800,
    "CONSOLE_PORT": 19801,
    "API_PORT": API,
    "WEB_PORT": WEB,
    "AI_BROKER_PORT": 28674,
    "AI_BRIDGE_PORT": BRIDGE,
}
HEARTBEAT = LOCAL / "agent-web.ready"
STOP = LOCAL / "agent-web.stop"
URL = f"https://127.0.0.1:{WEB}/login"
SERVICES = ("postgres", "redis", "minio")


class LabError(Exception):
    pass


def guard(root, cwd, env):
    if root != cwd or root.name != "AxisLab" or not (root / ".git").is_file():
        raise LabError("请在独立的 AxisLab 工作树根目录运行。")
    local = root / ".local"
    if local.resolve() != local:
        raise LabError("演练配置目录不能指向其他工作树。")
    if any(env.get(key) for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "COMPOSE_FILE")):
        raise LabError("请使用 Docker Desktop 本机默认环境，移除外部 Docker 配置覆盖。")
    for file, prefix in (("caseaxis.env", ""), ("ai-agent.env", "AI_")):
        path = local / file
        if not path.is_file() or path.resolve() != path:
            raise LabError("缺少独立演练配置或配置文件指向外部。")
        config = dotenv_values(path, interpolate=False)
        for key, port in PORTS.items():
            if key.startswith("AI_") == bool(prefix) and config.get(key) != str(port):
                raise LabError(f"演练端口 {key} 不符，已停止操作。")
        if any(k in env and env[k] != value for k, value in config.items()):
            raise LabError("当前终端存在与演练配置冲突的环境变量。")


def configure():
    guard(ROOT, Path.cwd().resolve(), os.environ)
    endpoint = subprocess.run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout.strip()
    if not endpoint.startswith(("npipe:////./pipe/", "unix:///")):
        raise LabError("仅支持 Docker Desktop 本机管道。")
    api = str(ROOT / "apps/business-api")
    sys.path.insert(0, api)
    os.environ.update(
        PYTHONPATH=os.pathsep.join((api, str(ROOT))),
        PYTHONUTF8="1",
        CASEAXIS_AGENT_LAB="1",
        CASEAXIS_AI_FIXTURES="1",
        CASEAXIS_DB=DB,
        CASEAXIS_LEGAL_MCP="disabled",
    )
    from scripts import ai_stack

    if ai_stack.location(True) != (DB, LOCAL / "ai-agent"):
        raise LabError("演练消息栈配置不匹配。")
    return ai_stack


def compose(*args):
    return subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            ".local/caseaxis.env",
            "-p",
            "caseaxis-agent-lab",
            "-f",
            "compose.yaml",
            *args,
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    ).stdout.strip()


def require_postgres():
    if compose("port", "postgres", "5432") != f"127.0.0.1:{PORTS['PG_PORT']}":
        raise LabError("请先启动专用演练数据库并核对端口。")


def password():
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise LabError("请在本机交互窗口设置密码。")
    require_postgres()
    from caseaxis.runtime import database

    from database.seeds.demo import enroll, interactive

    admin = database(DB, admin=True)
    try:
        if enroll(admin, "lead", interactive):
            print("演练主办 lead 密码已设置。")
        else:
            print("演练主办 lead 已有密码，保留原密码。")
    except ValueError as error:
        raise LabError(str(error)) from None
    finally:
        admin.dispose()


def occupied(port):
    with socket.socket() as sock:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
        return False


def web_status():
    try:
        if time.time() - HEARTBEAT.stat().st_mtime < 8:
            return HEARTBEAT.read_text(encoding="ascii")
    except FileNotFoundError:
        pass
    return None


def serve():
    from scripts.serve import services, wait_port

    nonce = uuid4().hex
    if web_status() or occupied(API) or occupied(WEB):
        raise LabError("演练工作台端口已占用。")
    with services(db=DB, api=API, web=WEB) as children:
        wait_port(WEB, children[1])
        HEARTBEAT.write_text(nonce, encoding="ascii")
        try:
            while all(child.poll() is None for child in children):
                if STOP.exists() and STOP.read_text(encoding="ascii") == nonce:
                    STOP.unlink()
                    return
                HEARTBEAT.touch()
                time.sleep(0.5)
            raise LabError("演练工作台意外退出。")
        finally:
            HEARTBEAT.unlink(missing_ok=True)


def start(stack, slots):
    web = web_status()
    ai = stack.status_of(True)
    if not web and (occupied(WEB) or occupied(API)):
        raise LabError("端口占用且没有演练工作台标识，保留现有进程。")
    if ai and slots and ai["slots"] != slots:
        raise LabError("演练槽数不同，请先核对在途任务，停机后再指定槽数。")
    if not ai and occupied(BRIDGE):
        raise LabError("演练调度端口已占用，保留现有进程。")
    if not web:
        for name in ("localhost.key", "localhost.cer"):
            path = LOCAL / name
            if not path.is_file() or path.resolve() != path:
                raise LabError("请先配置独立演练证书。")
    if not ai:
        # Compose v2 的 start 不支持 --wait。只启动已存在的演练容器。
        compose("start", *SERVICES)
        for _ in range(45):
            health = compose("ps", "--format", "{{.Service}} {{.Health}}")
            if all(f"{service} healthy" in health.splitlines() for service in SERVICES):
                break
            time.sleep(1)
        else:
            raise LabError("演练数据容器未全部就绪，请检查 Docker Desktop 后重试。")
        require_postgres()
        stack.launch(True, slots or 2)
    if not web:
        with (LOCAL / "agent-web.log").open("ab") as log:
            proc = subprocess.Popen(
                [sys.executable, "-m", "scripts.agent_lab", "serve"],
                cwd=ROOT,
                stdout=log,
                stderr=log,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        for _ in range(100):
            if proc.poll() is not None:
                break
            if web_status():
                print("演练工作台已启动", URL)
                return
            time.sleep(0.5)
        raise LabError("工作台未就绪，请检查 .local/agent-web.log 和演练状态。")
    print("复用演练工作台", URL)


def stop(stack):
    web = web_status()
    if not stack.status_of(True) and occupied(BRIDGE):
        raise LabError("无法确认调度进程归属，保留演练服务。")
    if web:
        STOP.write_text(web, encoding="ascii")
        for _ in range(50):
            if not web_status() and not occupied(API) and not occupied(WEB):
                break
            time.sleep(0.5)
    if web_status() or occupied(API) or occupied(WEB):
        raise LabError("工作台仍在运行或端口归属未知，保留演练服务。")
    stack.shutdown(True)
    if occupied(BRIDGE):
        raise LabError("演练调度尚未退出，保留数据服务。")
    compose("stop", *SERVICES)
    print("已停止演练服务，保留数据卷和检查点。")


def status(stack):
    ai = stack.status_of(True)
    print("演练工作台", URL if web_status() else "未检测到本脚本心跳")
    print(
        "演练调度", f"{ai['slots']} 槽，进程数 {len(ai['roles'])}/2" if ai else "无心跳"
    )
    print(
        "演练数据容器",
        compose("ps", "--status", "running", "--services").replace("\n", " ")
        or "未运行",
    )


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "action", choices=("start", "status", "password", "stop", "serve")
    )
    parser.add_argument("--slots", type=int, choices=(2, 8))
    args = parser.parse_args()
    if args.slots and args.action != "start":
        parser.error("仅 start 可指定槽数")
    stack = configure()
    if args.action == "password":
        password()
    elif args.action == "serve":
        serve()
    elif args.action == "status":
        status(stack)
    elif args.action == "stop":
        stop(stack)
    else:
        start(stack, args.slots)


if __name__ == "__main__":
    try:
        main()
    except LabError as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        raise SystemExit("操作中止，请用 status 核对演练状态。") from None
    except Exception as exc:  # noqa: BLE001 - 本机命令边界禁止输出可能含连接参数的异常正文
        raise SystemExit(
            f"演练命令失败（{type(exc).__name__}），请核对本机 Docker Desktop 和演练配置。"
        ) from None
