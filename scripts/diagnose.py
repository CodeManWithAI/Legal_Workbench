import os
from hashlib import sha256
from io import BytesIO
from time import sleep
from uuid import uuid4

from caseaxis.runtime import CFG, ROOT, Runtime
from minio import Minio
from sqlalchemy import text
from urllib3 import PoolManager, Timeout

BUCKET = "caseaxis-probes"


def storage():
    return Minio(
        "127.0.0.1:" + CFG["S3_PORT"],
        access_key="caseaxisprobe",
        secret_key=CFG["S3_PASSWORD"],
        secure=False,
        region="us-east-1",
        http_client=PoolManager(timeout=Timeout(connect=2, read=3), retries=False),
    )


def write_object(client, key):
    payload = os.urandom(1024)
    client.put_object(BUCKET, key, BytesIO(payload), len(payload))
    return sha256(payload).hexdigest()


def checksum(client, key):
    response = client.get_object(BUCKET, key)
    try:
        return sha256(response.read()).hexdigest()
    finally:
        response.close()
        response.release_conn()


def check_minio(rt):
    client = storage()
    key = "checks/" + uuid4().hex
    expected = write_object(client, key)
    try:
        if checksum(client, key) != expected:
            raise ValueError
        response = PoolManager().request(
            "GET",
            "http://127.0.0.1:" + CFG["S3_PORT"] + "/" + BUCKET + "/" + key,
            retries=False,
            timeout=2,
        )
        if response.status != 403:
            raise ValueError
    finally:
        client.remove_object(BUCKET, key)


def check_redis(rt):
    key = rt.prefix + "probe:" + uuid4().hex
    if not rt.cache.set(key, "probe", px=400, nx=True):
        raise ValueError
    if rt.cache.get(key) != "probe":
        raise ValueError
    sleep(0.55)
    if rt.cache.exists(key):
        raise ValueError


def check_postgres(rt):
    from alembic.script import ScriptDirectory

    with rt.db.connect() as conn:
        conn.execute(text("CREATE TEMP TABLE probe (value uuid) ON COMMIT DROP"))
        val = uuid4()
        conn.execute(text("INSERT INTO probe VALUES (:v)"), {"v": val})
        if conn.scalar(text("SELECT value FROM probe")) != val:
            raise ValueError
        # v15 仅用于隔离演练。日常分支按需逐级启用。
        scripts = ScriptDirectory(str(ROOT / "database/migrations"))
        expected = (
            {"v15_agents"} if rt.db.url.database == "caseaxis_test_agent_lab"
            else {"v14_legal", "v16_mining", "v17_fact_link", "v18_reasoning",
                  "v19_argument_review", "v20_strategy", "v21_cause_packs", "v22_parse_routes"}
        )
        versions = conn.scalars(text("SELECT version_num FROM alembic_version")).all()
        if len(versions) != 1 or versions[0] not in expected or not scripts.get_revision(versions[0]):
            raise ValueError
        lab, daily = conn.execute(text("""SELECT to_regclass('public.agent_flow') IS NOT NULL,
             to_regclass('public.argument_run') IS NOT NULL""")).one()
        if lab != (versions[0] == "v15_agents") or daily != (
            versions[0] in {"v19_argument_review", "v20_strategy", "v21_cause_packs", "v22_parse_routes"}
        ):
            raise ValueError
        strategy = conn.scalar(text("""SELECT count(*) FROM pg_tables
            WHERE schemaname='public' AND tablename IN ('strategy_comparison',
            'strategy_version','strategy_reference','strategy_decision')"""))
        if strategy != (4 if versions[0] in {"v20_strategy", "v21_cause_packs", "v22_parse_routes"} else 0):
            raise ValueError
        packs = conn.scalar(text("""SELECT count(*) FROM pg_tables
            WHERE schemaname='public' AND tablename IN ('rule_pack_event','case_rule_profile')"""))
        if packs != (2 if versions[0] in {"v21_cause_packs", "v22_parse_routes"} else 0):
            raise ValueError
        conn.rollback()


def report(rt):
    ready = True
    for name, probe in [
        ("PostgreSQL", check_postgres),
        ("Redis", check_redis),
        ("MinIO", check_minio),
    ]:
        try:
            probe(rt)
            print(name, "正常")
        # 单项探测失败后继续其余检查，只显示异常类型，避免泄露连接信息。
        except Exception as error:  # noqa: BLE001
            print(name, "不可用", type(error).__name__)
            ready = False
    print("整体就绪" if ready else "整体未就绪")
    return ready


if __name__ == "__main__":
    raise SystemExit(0 if report(Runtime()) else 1)
