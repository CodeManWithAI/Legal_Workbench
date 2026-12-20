"""Linux 进程只转交本池的固定合成任务。发布确认后才允许 Celery 应答。"""

import os
from uuid import UUID

from celery import Celery
from kombu import Exchange, Queue

POOL = os.environ["AXIS_POOL"]
POOLS = ("parse:ocr", "parse:asr", "extract:llm", "mining:agent", "research:rag")
if POOL not in POOLS:
    raise ValueError("unknown pool")

app = Celery("caseaxis", broker=os.environ["AXIS_BROKER"])
app.conf.update(
    task_queues=(Queue(POOL, exchange=Exchange(POOL), routing_key=POOL),),
    task_default_queue=POOL,
    accept_content=["json"],
    task_serializer="json",
    task_ignore_result=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"confirm_publish": True},
    task_reject_on_worker_lost=True,
    worker_enable_remote_control=False,
    worker_send_task_events=False,
)


@app.task(name="caseaxis.relay", bind=True, max_retries=3)
def relay(self, ticket):
    if (
        set(ticket) != {"event", "pool", "v"}
        or ticket["v"] != 1
        or ticket["pool"] != POOL
    ):
        raise ValueError("invalid ticket")
    if str(UUID(ticket["event"])) != ticket["event"]:
        raise ValueError("invalid event")
    try:
        with app.producer_or_acquire() as sender:
            sender.publish(
                ticket,
                exchange="",
                routing_key="ai.claim",
                declare=[Queue("ai.claim")],
                delivery_mode=2,
                serializer="json",
                retry=False,
                timeout=5,
            )
    except Exception as error:  # noqa: BLE001 - 不把连接信息写入重试消息
        raise self.retry(exc=RuntimeError(type(error).__name__), countdown=2) from None
