"""只管理本工程的独立关系服务。"""

import argparse
import base64
import json
import os
import secrets
import subprocess
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".local" / "graph.env"
PORT = "27479"
SECRET = "CASEAXIS_NEO4J_PASSWORD"


def load_env():
    if not CONFIG.is_file():
        return {}
    cfg = dotenv_values(CONFIG, interpolate=False)
    if cfg.get("CASEAXIS_NEO4J_PORT") != PORT or not cfg.get(SECRET):
        return {}
    return {"CASEAXIS_NEO4J_PORT": PORT, SECRET: cfg[SECRET]}


def check(env):
    credentials = base64.b64encode(("neo4j:" + env[SECRET]).encode()).decode()
    query = {"statements": [{"statement": "RETURN 1"}]}
    request = Request(
        f"http://127.0.0.1:{PORT}/db/neo4j/tx/commit",
        data=json.dumps(query).encode(),
        headers={"Authorization": "Basic " + credentials, "Content-Type": "application/json"},
    )
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
            result = json.load(response)
        return not result["errors"] and result["results"][0]["data"][0]["row"] == [1]
    except (OSError, ValueError, KeyError, IndexError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "status"])
    action = parser.parse_args().action
    if not CONFIG.exists() and action == "start":
        CONFIG.parent.mkdir(exist_ok=True)
        with CONFIG.open("x", encoding="ascii") as output:
            output.write(f"CASEAXIS_NEO4J_PORT={PORT}\n{SECRET}={secrets.token_hex(24)}\n")
    env = load_env()
    if not env:
        raise SystemExit("请核对独立图服务配置 .local/graph.env")
    if action != "status":
        endpoint = subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True
        ).strip()
        if os.getenv("DOCKER_HOST") or not endpoint.startswith(("npipe:////./pipe/", "unix:///")):
            raise SystemExit("请使用本机 Docker 引擎。")
        args = ["up", "-d"] if action == "start" else ["stop"]
        subprocess.run(
            ["docker", "compose", "-p", "caseaxis-graph", "-f", "compose.graph.yaml", *args],
            cwd=ROOT, env={**os.environ, **env}, check=True,
        )
        if action == "stop":
            return
    for _ in range(60 if action == "start" else 1):
        if check(env):
            print(f"Neo4j 本机连接正常，端口 {PORT}")
            return
        time.sleep(1)
    raise SystemExit("本机图服务未就绪。保留原数据卷，请检查服务状态。")


if __name__ == "__main__":
    main()
