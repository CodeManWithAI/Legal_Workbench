"""只连接回环地址。集合按库隔离，每批在 Milvus 内先限制窗口。"""

import atexit
import hashlib
import http.client
import json
import os
import subprocess
import threading
import time

from .semantic_input import EXE, GATEWAY, ROOT

_lock = threading.Lock()
_process = None
_service_lock = threading.Lock()
_next_start = 0.0


def _recover_vector_service():
    """仅在建索引时恢复已配置的本机服务，等待 Compose 健康检查。"""
    global _next_start
    with _service_lock:
        if time.monotonic() < _next_start:
            return
        if not (ROOT / ".local/retrieval.key").is_file():
            raise OSError("retrieval service not configured")
        command = "powershell.exe" if os.name == "nt" else "pwsh"
        try:
            subprocess.run(
                [command, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(ROOT / "scripts/retrieval.ps1"), "up"],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=180,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        finally:
            # 一批任务和并发等待者共用启动结果。冷却期间仍可连接手动恢复的服务。
            _next_start = time.monotonic() + 30


@atexit.register
def shutdown():
    global _process
    if _process is not None:
        _process.kill()
        _process.wait()
        _process.stdout.close()
        _process.stdin.close()
        _process = None


def embed(texts):
    global _process
    with _lock:
        if _process is None:
            env = {
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in {
                    "SYSTEMROOT",
                    "WINDIR",
                    "SYSTEMDRIVE",
                    "TEMP",
                    "TMP",
                    "USERPROFILE",
                    "PATH",
                    "LOCALAPPDATA",
                    "PROGRAMFILES",
                }
            }
            _process = subprocess.Popen(
                [str(EXE), "-I", str(GATEWAY / "retrieval_embeddings.py")],
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        timer = threading.Timer(300, _process.kill)
        timer.start()
        try:
            _process.stdin.write(json.dumps(texts).encode() + b"\n")
            _process.stdin.flush()
            version, vectors = json.loads(_process.stdout.readline(2_000_000))
            if not version or len(texts) != len(vectors) or any(len(v) != 1024 for v in vectors):
                raise ValueError()
            return version, vectors
        except (ValueError, OSError, TypeError):
            shutdown()
            raise
        finally:
            timer.cancel()


class Store:
    def __init__(self, name):
        self.collection = "axis_" + hashlib.sha256(name.encode()).hexdigest()[:24]

    def call(self, path, **kwargs):
        conn = http.client.HTTPConnection("127.0.0.1", 19539, timeout=10)
        try:
            key = (ROOT / ".local/retrieval.key").read_text(encoding="utf-8-sig").strip()
            conn.request(
                "POST",
                "/v2/vectordb/" + path,
                json.dumps(dict(collectionName=self.collection, **kwargs), allow_nan=False),
                {"Authorization": "Bearer root:" + key, "Content-Type": "application/json"},
            )
            response = conn.getresponse()
            result = json.loads(response.read())
            if response.status != 200 or result.get("code") != 0:
                raise ValueError("VECTOR_UNAVAILABLE")
            return result.get("data")
        finally:
            conn.close()

    def ensure(self):
        try:
            exists = self.call("collections/has")
        except (ConnectionError, TimeoutError):
            _recover_vector_service()
            exists = self.call("collections/has")
        if not exists["has"]:
            self.call(
                "collections/create",
                dimension=1024,
                metricType="COSINE",
                idType="VarChar",
                autoId=False,
                params={"max_length": "128", "consistencyLevel": "Strong"},
            )

    def put(self, keys, vectors):
        data = [{"id": k, "vector": v} for k, v in zip(keys, vectors, strict=True)]
        if self.call("entities/upsert", data=data)["upsertCount"] != len(data):
            raise ValueError("VECTOR_INCOMPLETE")

    def existing(self, keys):
        present = set()
        for start in range(0, len(keys), 300):
            hits = self.call(
                "entities/query",
                outputFields=["id"],
                consistencyLevel="Strong",
                filter="id in " + json.dumps(keys[start : start + 300]),
                limit=300,
            )
            present.update(row["id"] for row in hits)
        return present

    def remove(self, keys):
        for start in range(0, len(keys), 300):
            self.call("entities/delete", filter="id in " + json.dumps(keys[start : start + 300]))

    def search(self, vector, keys):
        scores = {}
        for start in range(0, len(keys), 300):
            batch = keys[start : start + 300]
            hits = self.call(
                "entities/search",
                data=[vector],
                limit=len(batch),
                filter="id in " + json.dumps(batch),
                consistencyLevel="Strong",
            )
            if {r["id"] for r in hits} != set(batch):
                raise ValueError("VECTOR_INCOMPLETE")
            scores.update({r["id"]: r["distance"] for r in hits if r["distance"] >= 0.52})
        return scores
