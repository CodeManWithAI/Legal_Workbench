"""本机可选 AI 服务。验证和桌面各用独立 Compose 工程。"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

from caseaxis.runtime import ROOT
from dotenv import dotenv_values

LOCAL = ROOT / ".local"
POOLS = ("ocr", "asr", "extract", "mining", "research")


def config(lab=False):
    agent = lab and os.getenv("CASEAXIS_AGENT_LAB") == "1"
    path = LOCAL / ("ai-agent.env" if agent else ("ai-lab.env" if lab else "ai.env"))
    if not path.exists():
        with path.open("x", encoding="utf8") as stream:
            for name in (
                "BROKER_PASSWORD",
                "WORKER_PASSWORD",
                "SERVICE_KEY",
                "GATEWAY_KEY",
            ):
                print("AI_" + name + "=" + secrets.token_hex(32), file=stream)
            print(
                "AI_BROKER_PORT="
                + ("28674" if agent else ("25674" if lab else "25673")),
                file=stream,
            )
            print(
                "AI_BRIDGE_PORT="
                + ("18484" if agent else ("18184" if lab else "18183")),
                file=stream,
            )
        if os.name == "nt":
            import getpass

            subprocess.run(
                [
                    "icacls.exe",
                    str(path),
                    "/inheritance:r",
                    "/grant:r",
                    getpass.getuser() + ":F",
                    "*S-1-5-18:F",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        else:
            path.chmod(0o600)
    values = dotenv_values(path, interpolate=False)
    return path, values


def compose(lab, *args, capture=False):
    path, _ = config(lab)
    command = [
        "docker",
        "compose",
        "--env-file",
        str(path),
        "-f",
        "compose.ai.yaml",
        "-p",
        "caseaxis-agent-bus"
        if path.name == "ai-agent.env"
        else ("caseaxis-ai-lab" if lab else "caseaxis-ai"),
    ]
    if lab:
        command.extend(["--profile", "lab"])
    command.extend(args)
    return subprocess.run(
        command,
        check=True,
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    )


def up(lab=False):
    if lab and os.getenv("CASEAXIS_AGENT_LAB") != "1":
        compose(True, "up", "-d", "--wait", "cache")
    compose(lab, "up", "-d", "--wait", "--wait-timeout", "150", "rabbit")
    # 密码由容器环境传给 rabbitmqctl，命令行和日志不打印明文。
    command = """set -eu
    if ! rabbitmqctl -q list_users | grep -q '^pool[[:space:]]'; then
        rabbitmqctl -q add_user pool "$WORKER_PASSWORD" >/dev/null
    fi
    groups='^(parse:ocr|parse:asr|extract:llm|mining:agent|research:rag|ai[.]claim)$'
    rabbitmqctl -q set_permissions -p axis pool "$groups" "^($groups|amq.default)$" "$groups" >/dev/null
    """
    compose(lab, "exec", "-T", "rabbit", "sh", "-c", command)
    compose(lab, "up", "-d", "--wait", *POOLS)


def env_for(cfg, role, lab):
    # 不从父进程透传供应商配置或其他服务的控制权限。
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
        "PATH",
        "PROGRAMFILES",
        "SYSTEMDRIVE",
        "COMSPEC",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
        AI_API="http://127.0.0.1:" + cfg["AI_BRIDGE_PORT"],
        AXIS_BROKER="amqp://axis:"
        + cfg["AI_BROKER_PASSWORD"]
        + "@127.0.0.1:"
        + cfg["AI_BROKER_PORT"]
        + "/axis",
        AI_KEY=cfg["AI_" + role + "_KEY"],
        AI_LAB=str(int(lab)),
    )
    return env


def location(lab):
    if lab and os.getenv("CASEAXIS_AGENT_LAB") == "1":
        return "caseaxis_test_agent_lab", LOCAL / "ai-agent"
    return (
        "caseaxis_test_ai_lab" if lab else "caseaxis_test_ai_check",
        LOCAL / ("ai-lab" if lab else "ai-desktop"),
    )


def prepare(lab):
    from caseaxis.runtime import database
    from sqlalchemy import text

    from database.migrate import migrate
    from database.seeds.demo import seed

    name, _ = location(lab)
    manager = database(admin=True)
    with manager.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        if not db.scalar(
            text("SELECT 1 FROM pg_database WHERE datname=:n"), {"n": name}
        ):
            db.execute(text(f'CREATE DATABASE "{name}"'))
    manager.dispose()
    admin = database(name, True)
    with admin.begin() as db:
        db.execute(
            text(
                "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO caseaxis_app"
            )
        )
    if name == "caseaxis_test_agent_lab":
        from caseaxis.agent_graph import initialize

        migrate(name, "v15_agents")
        initialize(name)
    else:
        migrate(name)
    seed(admin)
    admin.dispose()


def child_args(lab, role):
    _, cfg = config(lab)
    env = env_for(cfg, role, lab)
    folder = ROOT / "apps" / ("ai-service" if role == "SERVICE" else "model-gateway")
    exe = folder / ".venv/Scripts/python.exe"
    if role == "GATEWAY" and lab and os.environ.get("CASEAXIS_LAB_CPU") == "1":
        exe = LOCAL / "gateway-cpu/Scripts/python.exe"
    env.update(
        PYTHONPATH=str(folder),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )
    return [str(exe), str(ROOT / "apps/ai-service/orchestrate.py"), role], env


def children(lab, role):
    _, prefix = location(lab)
    cmd, env = child_args(lab, role)
    with prefix.with_suffix("." + role + ".log").open("ab") as log:
        return subprocess.Popen(
            cmd,
            env=env,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def isolated_cache(cfg):
    import redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    return redis.Redis(
        host="127.0.0.1",
        port=26384,
        password=cfg["AI_WORKER_PASSWORD"],
        socket_timeout=0.3,
        socket_connect_timeout=0.3,
        decode_responses=True,
        retry=Retry(NoBackoff(), 0),
    )


def supervisor(lab, slots, token):
    from threading import Thread

    import uvicorn
    from caseaxis.ai_bridge import application
    from caseaxis.runtime import Runtime

    name, prefix = location(lab)
    _, cfg = config(lab)
    rt = Runtime(name)
    if lab and name != "caseaxis_test_agent_lab":
        rt.cache.close()
        rt.cache = isolated_cache(cfg)
    status = prefix.with_suffix(".json")
    stop = prefix.with_suffix(".stop")
    server = uvicorn.Server(
        uvicorn.Config(
            application(rt, cfg, slots),
            host="127.0.0.1",
            port=int(cfg["AI_BRIDGE_PORT"]),
            access_log=False,
            log_level="error",
        )
    )
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    procs = {}
    try:
        for _ in range(100):
            if not thread.is_alive():
                raise RuntimeError("内部端口不可用")
            if server.started:
                break
            time.sleep(0.1)
        while thread.is_alive():
            if stop.exists() and stop.read_text(encoding="ascii") == token:
                break
            for role in ("SERVICE", "GATEWAY"):
                if role not in procs or procs[role].poll() is not None:
                    try:
                        procs[role] = children(lab, role)
                    except OSError:
                        pass
            tmp = prefix.with_suffix("." + token + ".tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "token": token,
                        "pid": os.getpid(),
                        "slots": slots,
                        "roles": {
                            k: p.pid for k, p in procs.items() if p.poll() is None
                        },
                    }
                ),
                encoding="ascii",
            )
            try:
                tmp.replace(status)
            except PermissionError:
                # Windows 读状态文件时可能短暂禁止重命名，下一轮覆盖。
                continue
            time.sleep(1)
    finally:
        for proc in procs.values():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=12)
        server.should_exit = True
        thread.join(timeout=6)
        rt.db.dispose()
        rt.cache.close()
        if status.exists() and json.loads(status.read_text())["token"] == token:
            status.unlink()


def status_of(lab):
    _, prefix = location(lab)
    file = prefix.with_suffix(".json")
    if file.is_file() and time.time() - file.stat().st_mtime < 8:
        return json.loads(file.read_text(encoding="ascii"))
    return None


def launch(lab, slots):
    if status_of(lab):
        print("AI 服务已在运行")
        return
    _, cfg = config(lab)
    with socket.socket() as s:
        if os.name == "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", int(cfg["AI_BRIDGE_PORT"])))
    prepare(lab)
    up(lab)
    _, prefix = location(lab)
    token = secrets.token_hex(16)
    cmd = [
        sys.executable,
        "-m",
        "scripts.ai_stack",
        "run",
        "--token",
        token,
        "--slots",
        str(slots),
    ]
    if lab:
        cmd.append("--lab")
    with prefix.with_suffix(".log").open("ab") as log:
        proc = subprocess.Popen(
            cmd,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    for _ in range(75):
        info = status_of(lab)
        if info and info["token"] == token:
            print("AI 独立运行环境已启动，模型状态请用 check 核实。")
            return
        if proc.poll() is not None:
            break
        time.sleep(0.4)
    raise RuntimeError("AI 服务未就绪")


def shutdown(lab, all_services=True):
    info = status_of(lab)
    if info:
        _, prefix = location(lab)
        prefix.with_suffix(".stop").write_text(info["token"], encoding="ascii")
        for _ in range(50):
            if not status_of(lab):
                break
            time.sleep(0.4)
        else:
            raise RuntimeError("仍有本机进程，保留任务代理")
    _, prefix = location(lab)
    settings = (
        "ai-agent.env"
        if prefix.name == "ai-agent"
        else ("ai-lab.env" if lab else "ai.env")
    )
    if all_services and (LOCAL / settings).is_file():
        compose(lab, "stop")


def check(lab, sample="pools", wait=55):
    from caseaxis import ai, ai_bridge
    from caseaxis.runtime import Runtime

    info = status_of(lab)
    if not info:
        print("AI 未启用，工作台仍可独立使用。")
        return False
    print("主机侧组件", sorted(info["roles"]), "请求槽", info["slots"])
    if set(info["roles"]) != {"SERVICE", "GATEWAY"}:
        print("部分进程未就绪，检查各独立环境的安装状态。")
        return False
    cmd, env = child_args(lab, "GATEWAY")
    env["CASEAXIS_AI_FIXTURES"] = "0"
    if not Path(cmd[0]).is_file():
        print("网关 Python 环境缺失。请运行 ai-install。")
        return False
    diagnostic = subprocess.run(
        [
            cmd[0],
            "-c",
            "from gateway.probe import diagnostics; from gateway.embedding import missing_files; import json; print(json.dumps([diagnostics(), missing_files()]))",
        ],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=40,
    )
    if diagnostic.returncode:
        print("模型网关环境未就绪")
        return False
    protocols, missing = json.loads(diagnostic.stdout)
    print("离线协议检查（不代表供应商连通）", json.dumps(protocols, ensure_ascii=False))
    present = not missing
    print(
        "本地原版权重",
        "存在，需单独推理验证"
        if present
        else "缺失，请按 BGE-M3.md 部署 " + ",".join(missing),
    )
    protocol_ok = all(item["protocol"] == "ok" for item in protocols.values())
    os.environ["CASEAXIS_AI_FIXTURES"] = "1"
    rt = Runtime(location(lab)[0])
    try:
        rid = ai_bridge.synthetic(rt, sample)["run_id"]
        print("合成任务编号", rid, flush=True)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            with rt.db.begin() as db:
                row = ai.run_row(db, rid)
            if row.state in ai.FINAL or row.state == "BLOCKED":
                print(row.state, row.completed, row.total, row.reason or "")
                return row.state == "SUCCEEDED" and present and protocol_ok
            time.sleep(0.6)
        print("检查超时，保留原编号供核对。")
        return False
    finally:
        rt.db.dispose()
        rt.cache.close()


def trace(lab, run_id):
    from caseaxis.runtime import Runtime
    from sqlalchemy import text

    rt = Runtime(location(lab)[0])
    try:
        with rt.db.begin() as db:
            rows = (
                db.execute(
                    text("""SELECT seq,state,reason,completed,failed,occurred_at
                 FROM ai_run_event WHERE run_id=:id ORDER BY seq"""),
                    {"id": run_id},
                )
                .mappings()
                .all()
            )
            if not rows:
                raise SystemExit("未找到本环境的合成任务。")
            jobs = db.execute(
                text("""SELECT u.pool,u.shard,u.state,u.sends,
                     a.attempt_no,a.reason,a.started_at,a.ended_at,i.model,i.outcome,i.elapsed_ms
                FROM work_unit u LEFT JOIN work_attempt a ON u.id=a.unit_id
                LEFT JOIN invocation_log i ON a.id=i.attempt_id
                WHERE u.run_id=:id ORDER BY u.shard,a.attempt_no"""),
                {"id": run_id},
            ).mappings()
            print(
                json.dumps(
                    {
                        "events": list(map(dict, rows)),
                        "attempts": list(map(dict, jobs)),
                    },
                    default=str,
                )
            )
    finally:
        rt.db.dispose()
        rt.cache.close()


def main():
    from uuid import UUID

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=["start", "stop", "run", "check", "embedding", "prepare", "trace"],
    )
    parser.add_argument("--run-id", type=UUID)
    parser.add_argument("--lab", action="store_true")
    parser.add_argument("--slots", type=int, choices=range(1, 9), default=8)
    parser.add_argument("--token")
    args = parser.parse_args()
    if args.action == "run":
        if not args.token:
            raise ValueError("缺少进程标识")
        supervisor(args.lab, args.slots, args.token)
    elif args.action == "trace":
        if not args.run_id:
            parser.error("请提供 --run-id")
        trace(args.lab, args.run_id)
    elif args.action == "prepare":
        prepare(args.lab)
    elif args.action == "start":
        launch(args.lab, args.slots)
    elif args.action == "stop":
        shutdown(args.lab)
    elif args.action == "check":
        if not check(args.lab) and status_of(args.lab):
            raise SystemExit(2)
    elif not check(args.lab, "local", 180):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
