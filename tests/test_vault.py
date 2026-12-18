import pytest
from caseaxis.runtime import CFG
from caseaxis.vault import Vault
from minio.error import S3Error
from urllib3 import PoolManager

from scripts.diagnose import storage


def test_vault(runtime):
    v = Vault(runtime)
    assert v.test
    for kind in ["parts", "pending", "isolated", "original"]:
        k, version = v.put(kind, b"synthetic")
        try:
            assert v.read(k, version) == b"synthetic"
            with pytest.raises(S3Error):
                storage().get_object(v.bucket(k), k)
            url = "http://127.0.0.1:" + CFG["S3_PORT"] + "/" + v.bucket(k) + "/" + k
            assert PoolManager().request("GET", url).status == 403
            if kind == "original":
                with pytest.raises(ValueError):
                    v.read(k)
        finally:
            v.remove(k, version)
