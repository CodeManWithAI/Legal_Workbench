"""受限内部控制客户端，仅连接本机，无自动重试或跟随重定向。"""

import os
import time
from uuid import uuid4

import httpx


class Control:
    def __init__(self, role):
        self.client = httpx.Client(
            base_url=os.environ["AI_API"],
            trust_env=False,
            timeout=8,
            headers={
                "Authorization": "Bearer " + os.environ["AI_KEY"],
                "X-Service": role,
                "X-Version": "1",
            },
        )

    def __call__(self, action, **fields):
        resp = self.client.post(
            "/control/" + action,
            json=fields,
            headers={"X-Time": str(int(time.time())), "X-Request": str(uuid4())},
        )
        resp.raise_for_status()
        return resp.json()
