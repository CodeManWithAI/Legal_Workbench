from pathlib import Path

import redis
from cryptography.fernet import Fernet
from dotenv import dotenv_values
from redis.backoff import NoBackoff
from redis.retry import Retry
from sqlalchemy import URL, create_engine

ROOT = Path(__file__).resolve().parents[3]
CFG = dotenv_values(ROOT / ".local/caseaxis.env", interpolate=False)


def db_url(name="caseaxis", admin=False):
    return URL.create(
        "postgresql+psycopg",
        username="postgres" if admin else "caseaxis_app",
        password=CFG["PG_ADMIN" if admin else "PG_PASSWORD"],
        host="127.0.0.1",
        port=int(CFG["PG_PORT"]),
        database=name,
    )


def database(name="caseaxis", admin=False):
    return create_engine(
        db_url(name, admin),
        pool_pre_ping=True,
        pool_timeout=3,
        hide_parameters=True,
        connect_args=dict(
            connect_timeout=3, options="-c statement_timeout=5000 -c lock_timeout=3500"
        ),
    )


class Runtime:
    def __init__(self, name="caseaxis"):
        self.db = database(name)
        self.cipher = Fernet(CFG["MASTER_KEY"])
        self.prefix = f"caseaxis:{name}:"
        self.cache = redis.Redis(
            host="127.0.0.1",
            port=int(CFG["CACHE_PORT"]),
            password=CFG["CACHE_PASSWORD"],
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            retry=Retry(NoBackoff(), 0),
        )

    def now(self):
        import time

        return int(time.time())
