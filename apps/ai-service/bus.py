"""队列只发送一次性标识，不携带正文或业务凭据。"""

import os
from uuid import UUID, uuid4

from celery import Celery
from kombu import Connection, Exchange, Queue

POOLS = ("parse:ocr", "parse:asr", "extract:llm", "mining:agent", "research:rag")
CONTROL = Queue("ai.claim", routing_key="ai.claim")
GATEWAY = Queue("ai.gateway", routing_key="ai.gateway")


def app():
    client = Celery("axis", broker=os.environ["AXIS_BROKER"])
    client.conf.update(
        accept_content=["json"],
        task_serializer="json",
        task_ignore_result=True,
        task_queues=tuple(
            Queue(pool, exchange=Exchange(pool), routing_key=pool) for pool in POOLS
        ),
        task_default_queue=POOLS[0],
        broker_transport_options={"confirm_publish": True},
        broker_connection_timeout=3,
        task_publish_retry=False,
    )
    return client


def relay(client, ticket):
    if ticket["pool"] not in POOLS:
        raise ValueError("unknown pool")
    client.send_task(
        "caseaxis.relay",
        args=[ticket],
        queue=ticket["pool"],
        serializer="json",
        delivery_mode=2,
        ignore_result=True,
        retry=False,
    )


def channel():
    return Connection(
        os.environ["AXIS_BROKER"],
        connect_timeout=4,
        transport_options={"confirm_publish": True},
    )


def valid(data):
    try:
        return (
            set(data) == {"v", "event", "pool"}
            and data["v"] == 1
            and data["pool"] in POOLS
            and str(UUID(data["event"])) == data["event"]
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def verify(action):
    with channel() as conn:
        q = conn.SimpleQueue(CONTROL, accept=["json"])
        if action == "publish":
            client = app()
            for pool in POOLS:
                relay(client, {"v": 1, "event": str(uuid4()), "pool": pool})
            print("confirmed", len(POOLS))
            return
        found = set()
        for _ in POOLS:
            msg = q.get(timeout=25)
            assert valid(msg.payload)
            found.add(msg.payload["pool"])
            msg.ack()
        assert found == set(POOLS)
        print("received", sorted(found))


if __name__ == "__main__":
    import sys

    verify(sys.argv[1])
