"""隔离数据库逐路计时。使用真实领取事务与合成回执，不启动消息栈。"""

from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from threading import Barrier

from caseaxis import agent_flow as flow
from caseaxis import agent_graph as graph
from caseaxis import ai_dispatch as queue
from sqlalchemy import text

from tests import test_agent_flow
from tests.test_agent_flow import decide, start
from tests.test_ai_dispatch import complete, route
from tests.test_ai_storage import create

lab = test_agent_flow.lab
ctx = test_agent_flow.ctx


def timeline(db, rid, label):
    rows = db.execute(
        text("""SELECT b.skill, u.ready_at, u.queued_at, a.started_at, u.finished_at
            FROM agent_branch b JOIN work_unit u ON b.unit_id=u.id
            JOIN work_attempt a ON a.unit_id=u.id
            WHERE b.run_id=:rid AND b.phase='INITIAL' ORDER BY u.shard"""),
        {"rid": rid},
    ).all()
    assert tuple(r.skill for r in rows) == tuple(graph.INITIAL)
    assert max(r.queued_at for r in rows) <= min(r.started_at for r in rows)
    origin = min(r.ready_at for r in rows)
    print(f"\n{label}，以 {origin.isoformat()} 为起点，就绪、入队、开始、完成（毫秒）")
    for skill, ready, queued, started, finished in rows:
        assert ready <= queued <= started <= finished
        print(
            skill,
            *(
                round((v - origin).total_seconds() * 1000, 3)
                for v in (ready, queued, started, finished)
            ),
        )
    return rows


def test_two_slots_slow_branch_does_not_block_other_five(lab, ctx):
    with lab.db.begin() as db:
        rid = start(db, ctx)
    # 从受理事务之外确认，六项一次可见，尚未有任何执行尝试。
    with lab.db.begin() as db:
        assert (
            db.scalar(
                text("""SELECT count(*) FROM work_unit u
            JOIN ai_outbox o ON o.unit_id=u.id
            WHERE u.run_id=:r AND u.state='QUEUED' AND u.active_attempt_no=0 AND o.state='ready'"""),
                {"r": rid},
            )
            == 6
        )
        route(db)
        slow = queue.claim(db, 2)
        call = queue.begin(db, slow)
        assert call
    for remaining in range(4, -1, -1):
        with lab.db.begin() as db:
            lease = queue.claim(db, 2)
            assert lease and not queue.claim(db, 2)
            assert (
                db.scalar(
                    text(
                        "SELECT count(*) FROM work_unit WHERE run_id=:r AND state='QUEUED'"
                    ),
                    {"r": rid},
                )
                == remaining
            )
            complete(db, lease)
    with lab.db.begin() as db:
        assert queue.finish(
            db,
            slow,
            {
                "call": call["call"],
                "model": call["model"],
                "usage": {"input_tokens": 10},
                "reason": None,
                "elapsed_ms": 12,
            },
        )
        rows = timeline(db, rid, "两槽 A")
        assert all(
            rows[0].started_at <= r.started_at <= r.finished_at <= rows[0].finished_at
            for r in rows[1:]
        )
        assert all(a.finished_at <= b.started_at for a, b in pairwise(rows[1:]))
        flow.recover(db)
        decide(db, ctx, rid, "skip")


def test_eight_slots_four_per_competing_case_and_one_last_winner(lab, ctx, space):
    actors = [ctx]
    with space[1].begin() as admin:
        for _ in range(2):
            scope, cid, member = create(admin)
            actors.append(dict(scope, cid=cid, member=member))
    with lab.db.begin() as db:
        a, b = (start(db, p) for p in actors[:2])
        route(db)
        leases = {a: [], b: []}
        for _ in range(8):
            lease = queue.claim(db, 8)
            run, _ = queue.current(db, lease)
            leases[str(run.id)].append(lease)
        assert len(leases[a]) == len(leases[b]) == 4
        # B 还持有一个槽，A 仍有两项等待。即使空出三槽，竞争时也不能给 A 第五个槽。
        for i in range(5):
            complete(db, leases[b].pop())
            if i < 2:
                lease = queue.claim(db, 8)
                assert str(queue.current(db, lease)[0].id) == b
                leases[b].append(lease)
        assert len(leases[b]) == 1 and not queue.claim(db, 8)
        c = start(db, actors[2])
        route(db)
        leases[c] = [queue.claim(db, 8) for _ in range(2)]
        assert all(leases[c])

    barrier = Barrier(4)

    def compete():
        with lab.db.begin() as db:
            barrier.wait(timeout=10)
            return queue.claim(db, 8)

    with ThreadPoolExecutor(max_workers=4) as workers:
        attempts = [workers.submit(compete) for _ in range(4)]
        winners = list(filter(None, (f.result(timeout=20) for f in attempts)))
    assert len(winners) == 1
    with lab.db.begin() as db:
        assert str(queue.current(db, winners[0])[0].id) == c
        leases[c].extend(winners)
        # C 才占三槽，还有三项就绪。放大请求的槽数也不得突破物理上限八。
        assert not queue.claim(db, 8) and not queue.claim(db, 16)
        for group in leases.values():
            for lease in group:
                complete(db, lease)
        for _ in range(5):
            complete(db, queue.claim(db, 8))
        assert not queue.claim(db, 8)
        flow.recover(db)
        for label, rid, actor in zip("ABC", (a, b, c), actors, strict=True):
            timeline(db, rid, "八槽 " + label)
            decide(db, actor, rid, "skip")
