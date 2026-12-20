"""主机侧调度。数据库确认领取、投递和结果，代理故障时保留数据库恢复依据。"""

import time
from concurrent.futures import ThreadPoolExecutor
from queue import Empty
from threading import Event, Thread
from uuid import UUID

from bus import CONTROL, GATEWAY, app, channel, relay, valid
from control import Control


def service(control):
    client = app()
    with channel() as conn:
        inbox = conn.SimpleQueue(CONTROL, accept=["json"])
        out = conn.SimpleQueue(GATEWAY, accept=["json"])
        deadline = 0
        while True:
            if time.monotonic() >= deadline:
                control("ping")
                control("recover")
                deadline = time.monotonic() + 3
            tickets = control("outgoing")
            for ticket in tickets:
                relay(client, ticket)
                control("confirm", event=ticket["event"])
            for _ in range(32):
                try:
                    message = inbox.get(block=False)
                except Empty:
                    break
                if valid(message.payload):
                    control(
                        "delivered",
                        event=message.payload["event"],
                        pool=message.payload["pool"],
                    )
                message.ack()
            for _ in range(8):
                lease = control("claim")
                if not lease:
                    break
                out.put(
                    {"v": 1, "lease": lease},
                    serializer="json",
                    delivery_mode=2,
                    routing_key=GATEWAY.name,
                )
            time.sleep(0.15 if tickets else 0.35)


def inference(control, lease):
    mode = control("ready", lease=lease)
    if not mode:
        return
    stop = Event()

    def heartbeat():
        while not stop.wait(8):
            try:
                if not control("heartbeat", lease=lease):
                    break
            except httpx.HTTPError:
                break

    import httpx

    pulse = Thread(target=heartbeat, daemon=True)
    pulse.start()
    try:
        if mode == "local":
            try:
                from gateway.embedding import get_engine

                engine = get_engine()
                version = engine.load()["version"]
            except Exception as exc:  # noqa: BLE001 - 第三方加载错误只记录类型
                print("gateway", type(exc).__name__, flush=True)
                version = "missing"
            spec = control("local", lease=lease, version=version)
        else:
            spec = control("begin", lease=lease)
    except Exception:
        stop.set()
        raise
    if not spec:
        stop.set()
        return
    start = time.monotonic()
    metrics = {}
    reason = None
    try:
        if spec["capability"] == "embedding":
            result = engine.embed(["合成测试。借款已归还。"], expected_version=version)
            if time.monotonic() - start > 30:
                raise TimeoutError()
            if len(result["vectors"]) != 1 or len(result["vectors"][0]) != 1024:
                raise ValueError()
            values = result["usage"]
            metrics["batch_size"] = max(values["batch_sizes"])
            metrics[values["device"]] = 1
        else:
            from gateway.probe import simulate

            time.sleep(spec.get("delay_ms", 0) / 1000)
            answer = simulate(spec["capability"])
            if answer["status"] != "ok" or answer["outcome"] != "offline":
                raise ValueError()
            values = answer["usage"]
        metrics.update(
            {
                k: v
                for k, v in values.items()
                if k
                in (
                    "pages",
                    "seconds",
                    "documents",
                    "input_tokens",
                    "output_tokens",
                    "cached_tokens",
                    "total_tokens",
                    "vectors",
                    "texts",
                    "rss_bytes",
                    "peak_cuda_bytes",
                )
                and type(v) in (int, float)
            }
        )
        metrics["calls"] = 1
    except TimeoutError:
        reason = "TIMEOUT"
    except ValueError:
        reason = "QUALITY"
    except Exception as exc:  # noqa: BLE001 - 推理边界不透传材料和异常文本
        print("gateway", type(exc).__name__, flush=True)
        reason = "CONFIG" if spec["mode"] == "local" else "UNAVAILABLE"
    finally:
        stop.set()
    return control(
        "finish",
        lease=lease,
        report={
            "call": spec["call"],
            "model": spec["model"],
            "usage": metrics,
            "reason": reason,
            "elapsed_ms": round((time.monotonic() - start) * 1000),
        },
    )


def gateway(control):
    with channel() as conn, ThreadPoolExecutor(max_workers=8) as pool:
        inbox = conn.SimpleQueue(GATEWAY, accept=["json"])
        active = {}
        deadline = 0
        while True:
            if time.monotonic() >= deadline:
                control("ping")
                deadline = time.monotonic() + 3
            for future in list(active):
                if future.done():
                    msg = active.pop(future)
                    future.result()
                    msg.ack()
            if len(active) >= 8:
                time.sleep(0.1)
                continue
            try:
                msg = inbox.get(block=False)
            except Empty:
                time.sleep(0.15)
                continue
            try:
                payload = msg.payload
                if set(payload) != {"lease", "v"} or payload["v"] != 1:
                    raise ValueError()
                lease = str(UUID(payload["lease"]))
            except (TypeError, ValueError, KeyError, AttributeError):
                msg.reject(requeue=False)
                continue
            active[pool.submit(inference, control, lease)] = msg


if __name__ == "__main__":
    import sys

    role = sys.argv[1]
    controller = Control(role)
    while True:
        try:
            {"SERVICE": service, "GATEWAY": gateway}[role](controller)
        except Exception as exc:  # noqa: BLE001 - 重连时只输出错误分类
            print(
                role,
                type(exc).__name__,
                getattr(getattr(exc, "response", None), "status_code", None),
                flush=True,
            )
            time.sleep(2)
