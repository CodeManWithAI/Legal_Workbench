"""本机私有对象，服务端生成键，原件按精确版本读回。"""

from hashlib import sha256
from io import BytesIO
from uuid import uuid4

from minio import Minio
from urllib3 import PoolManager, Timeout

from .runtime import CFG


def digest(data):
    return sha256(data).hexdigest()


class Vault:
    def __init__(self, rt):
        name = rt.db.url.database
        self.test = name.startswith("caseaxis_test_")
        self.prefix = name + "/"
        self.client = Minio(
            "127.0.0.1:" + CFG["S3_PORT"],
            access_key="caseaxisintake",
            secret_key=CFG["INTAKE_PASSWORD"],
            secure=False,
            region="us-east-1",
            http_client=PoolManager(timeout=Timeout(connect=2, read=6), retries=False),
        )

    def bucket(self, key):
        if self.test:
            return "caseaxis-lab"
        return "caseaxis-vault" if key.startswith("original/") else "caseaxis-stage"

    def check(self, key):
        kind, _, suffix = key.partition("/")
        if (
            kind not in ("parts", "pending", "isolated", "original")
            or not suffix.startswith(self.prefix)
            or ".." in suffix
        ):
            raise ValueError("无效的对象标识")

    def put(self, kind, body):
        key = kind + "/" + self.prefix + uuid4().hex
        self.check(key)
        obj = self.client.put_object(self.bucket(key), key, BytesIO(body), len(body))
        if kind == "original" and not obj.version_id:
            raise ValueError("原件版本不可用")
        return key, obj.version_id

    def read(self, key, version=None, limit=None):
        self.check(key)
        if key.startswith("original/") and not version:
            raise ValueError("缺少版本")
        f = self.client.get_object(self.bucket(key), key, version_id=version)
        try:
            return f.read() if limit is None else f.read(limit + 1)
        finally:
            f.close()
            f.release_conn()

    def remove(self, key, version=None):
        self.check(key)
        if key.startswith("original/") and not self.test:
            raise ValueError("原件不可删除")
        self.client.remove_object(self.bucket(key), key, version_id=version)
