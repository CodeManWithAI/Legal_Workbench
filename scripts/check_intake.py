"""独立收件诊断，不使用案件材料，离线扫描不可用时返回非零。"""

import io

from caseaxis.inspection import scan
from caseaxis.runtime import CFG, Runtime
from caseaxis.vault import Vault
from minio import Minio
from PIL import Image
from urllib3 import PoolManager, Timeout


def check():
    data = io.BytesIO()
    Image.new("RGB", (8, 8)).save(data, format="PNG")
    ready = True
    try:
        v = Vault(Runtime())
        for kind in ("parts", "pending", "isolated"):
            key, version = v.put(kind, data.getvalue())
            try:
                if v.read(key, version) != data.getvalue():
                    raise ValueError
            finally:
                v.remove(key, version)
        control = Minio(
            "127.0.0.1:" + CFG["S3_PORT"],
            access_key="caseaxisadmin",
            secret_key=CFG["S3_ADMIN"],
            secure=False,
            region="us-east-1",
            http_client=PoolManager(timeout=Timeout(connect=2, read=5), retries=False),
        )
        if control.get_bucket_versioning("caseaxis-vault").status != "Enabled":
            raise ValueError("只读版本未启用")
        print("收件暂存与隔离存储正常，原件桶版本控制已启用")
    except Exception as exc:  # noqa: BLE001 不记录存储路径
        print("收件存储不可用", type(exc).__name__)
        ready = False
    result = scan(data.getvalue(), "probe.png")
    print("离线安全检查", result[0])
    return ready and result[0] == "ACCEPTED"


if __name__ == "__main__":
    raise SystemExit(0 if check() else 1)
