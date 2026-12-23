"""按账期锁定三个预算账户。待核金额始终包含在未结预占中。"""

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy import text

from .protocol import Problem

CENT = Decimal("0.000001")
ZERO = Decimal(0)
METRICS = frozenset(
    {
        "pages",
        "input_tokens",
        "cached_tokens",
        "output_tokens",
        "seconds",
        "documents",
        "texts",
        "vectors",
        "rss_bytes",
        "peak_cuda_bytes",
        "calls",
        "total_tokens",
        "batch_size",
        "cpu",
        "cuda",
    }
)


def money(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError("金额须为非负有限数")
    return amount.quantize(CENT, rounding=ROUND_CEILING)


def estimate(amounts, rates):
    """单价以元/计量单位传入，未知上限不可默认为零。"""
    if not amounts or not set(amounts) <= rates.keys():
        raise ValueError("缺少计量上界或费率")
    total = ZERO
    for k, value in amounts.items():
        qty, rate = Decimal(str(value)), Decimal(str(rates[k]))
        if not qty.is_finite() or not rate.is_finite() or min(qty, rate) < 0:
            raise ValueError("计量项异常")
        total += qty * rate
    return money(total)


def warning(account, thresholds=(50, 80, 90, 100)):
    if not account.ceiling:
        return 100
    pct = 100 * (account.reserved + account.settled) / account.ceiling
    return max((level for level in thresholds if pct >= level), default=0)


def accounts(db, run, defaults=None):
    """统一锁顺序。运行所处的账期在创建时固定，不随重投改变。"""
    period = run.created_at.strftime("%Y-%m")
    result = []
    for idx, (level, cid, tid) in enumerate(
        (("firm", None, None), ("case", run.case_id, None), ("task", run.case_id, run.id))
    ):
        currency = "SIM" if getattr(run, "sample", None) == "evidence-lab" else "CNY"
        vals = {"f": run.firm_id, "c": cid, "r": tid, "p": period, "l": level, "currency": currency}
        if defaults is not None:
            db.execute(
                text("""INSERT INTO budget_account(firm_id,case_id,run_id,period_key,level,ceiling,currency)
              VALUES(:f,:c,:r,:p,:l,:ceiling,:currency) ON CONFLICT DO NOTHING"""),
                dict(vals, ceiling=defaults[idx]),
            )
        result.append(
            db.execute(
                text("""SELECT * FROM budget_account WHERE firm_id=:f
          AND case_id IS NOT DISTINCT FROM cast(:c as uuid) AND run_id IS NOT DISTINCT FROM cast(:r as uuid)
          AND period_key=:p AND level=:l AND currency=:currency FOR UPDATE"""),
                vals,
            ).one()
        )
    return result


def _call(db, run_id, call):
    if call is None:
        return None
    row = db.execute(
        text("""SELECT call_key,mode,usage FROM invocation_log
             WHERE run_id=:r AND call_key=:call FOR UPDATE"""),
        {"r": run_id, "call": call},
    ).first()
    if not row:
        raise Problem(404)
    return row


def _duplicate(db, run_id, key, event, amount, call, meter="CNY", qty=1, reversal=None):
    """同一个物理调用的同一计量项不能换一个消息键再记一次。"""
    rows = db.execute(
        text("""SELECT event,amount,call_id,meter,quantity,reversal_of FROM usage_entry
      WHERE run_id=:r AND (entry_key=:k OR reversal_of=CAST(:rev AS uuid) OR
          (call_id=CAST(:call AS uuid) AND meter=:meter AND
            (event=:event OR (event IN ('confirm','settle') AND :event IN ('confirm','settle')))))"""),
        {"r": run_id, "k": key, "rev": reversal, "call": call, "meter": meter, "event": event},
    ).all()
    for row in rows:
        if (
            row.event != event
            or str(row.call_id) != str(call)
            or str(row.reversal_of) != str(reversal)
            or row.meter != meter
            or row.quantity != qty
            or (amount is not None and row.amount != amount)
        ):
            raise Problem(409, "KEY_CONFLICT")
    return bool(rows)


def entry(db, run_id, key, event, amount=ZERO, call=None, meter="CNY", qty=1, reversal=None):
    if meter == "CNY" and db.scalar(
        text("SELECT sample='evidence-lab' FROM ai_run WHERE id=:id"), {"id": run_id}
    ):
        meter = "SIM"
    if event == "usage" and (not call or meter not in METRICS or amount != ZERO):
        raise ValueError("用量应绑定物理调用且不重复计费")
    _call(db, run_id, call)
    quantity = Decimal(str(qty))
    if not quantity.is_finite() or quantity < 0:
        raise ValueError("计量值须为非负有限数")
    quantity = quantity.quantize(CENT, rounding=ROUND_HALF_UP)
    args = (run_id, key, event, amount, call, meter, quantity, reversal)
    if _duplicate(db, *args):
        return None
    inserted = db.scalar(
        text("""INSERT INTO usage_entry
       (run_id,call_id,entry_key,event,amount,meter,quantity,reversal_of)
       VALUES (:r,:call,:k,:e,:amt,:m,:qty,:rev) ON CONFLICT DO NOTHING RETURNING id"""),
        {
            "r": run_id,
            "call": call,
            "k": key,
            "e": event,
            "amt": amount,
            "m": meter,
            "qty": quantity,
            "rev": reversal,
        },
    )
    if not inserted:
        _duplicate(db, *args)
    return inserted


def reserve(db, run, amount, *, mandatory=True, defaults=None, key=None):
    amount = money(amount)
    rows = accounts(db, run, defaults)
    key = key or uuid4()
    prior = db.execute(
        text("SELECT run_id,requested FROM budget_hold WHERE reservation_key=:k"), {"k": key}
    ).all()
    if prior:
        if len(prior) != 3 or any(row.run_id != run.id or row.requested != amount for row in prior):
            raise Problem(409, "KEY_CONFLICT")
        return True
    if any(
        row.ceiling - row.reserved - row.settled - (0 if mandatory else row.protected) < amount
        for row in rows
    ):
        return False
    for row in rows:
        params = {"k": key, "a": row.id, "r": run.id, "q": amount}
        db.execute(
            text("""INSERT INTO budget_hold(reservation_key,account_id,run_id,remaining,requested)
                    VALUES(:k,:a,:r,:q,:q)"""),
            params,
        )
        db.execute(text("UPDATE budget_account SET reserved=reserved+:q WHERE id=:a"), params)
    entry(db, run.id, "hold:" + str(key), "reserve", amount)
    return True


def _unconfirmed(db, run_id, call):
    """调用之间不能相互挪用待核额。账本未关联调用的演算也单独核对。"""
    return db.scalar(
        text("""SELECT coalesce(sum(CASE WHEN event='pending' THEN amount
                ELSE -amount END),0) FROM usage_entry WHERE run_id=:r
                AND call_id IS NOT DISTINCT FROM CAST(:call AS uuid)
                AND event IN ('pending','confirm','clear')"""),
        {"r": run_id, "call": call},
    )


def adjust(db, run, key, kind, amount=None, call=None, *, reservation=None):
    """调用方持有业务事务。按律所、案件、任务、调用的固定顺序串行更新。"""
    pending_only = kind in ("confirm", "clear")
    rows = accounts(db, run)
    invocation = _call(db, run.id, call)
    if amount is not None:
        amount = money(amount)
    if _duplicate(
        db,
        run.id,
        key,
        kind,
        amount,
        call,
        "SIM" if getattr(run, "sample", None) == "evidence-lab" else "CNY",
    ):
        return False
    if pending_only:
        outstanding = _unconfirmed(db, run.id, call)
        if amount is None:
            amount = outstanding
        if amount > outstanding:
            raise Problem(409, "QUOTA_EXCEEDED")
    elif (
        kind == "settle"
        and call
        and _unconfirmed(db, run.id, call)
        or kind == "pending"
        and call
        and db.scalar(
            text("""SELECT 1 FROM usage_entry
              WHERE run_id=:r AND call_id=:call AND event IN ('settle','confirm','clear')"""),
            {"r": run.id, "call": call},
        )
    ):
        raise Problem(409, "STATE_CONFLICT")
    deltas = {
        "pending": (0, 1, 0),
        "release": (-1, 0, 0),
        "settle": (-1, 0, 1),
        "confirm": (-1, -1, 1),
        "clear": (-1, -1, 0),
    }
    reserve_delta, pending_delta, paid_delta = deltas[kind]
    allocations = []
    for account in rows:
        holds = db.execute(
            text("""SELECT reservation_key,
                 CASE WHEN :only THEN pending ELSE remaining-pending END AS available
                FROM budget_hold WHERE run_id=:r AND account_id=:a
                AND (CAST(:hold AS uuid) IS NULL OR reservation_key=:hold)
                ORDER BY reservation_key FOR UPDATE"""),
            {"r": run.id, "a": account.id, "only": pending_only, "hold": reservation},
        ).all()
        available = sum((h.available for h in holds), ZERO)
        if amount is None:
            amount = available
        if available < amount:
            raise Problem(409, "QUOTA_EXCEEDED")
        allocations.append((account, holds))
    if invocation and invocation.mode == "local" and paid_delta and amount:
        raise Problem(409, "STATE_CONFLICT")
    if not entry(db, run.id, key, kind, amount, call):
        return False
    for row, holds in allocations:
        left = amount
        for hold in holds:
            used = min(left, hold.available)
            if not used:
                continue
            db.execute(
                text("""UPDATE budget_hold SET remaining=remaining+:d,pending=pending+:p
                      WHERE reservation_key=:k AND account_id=:a"""),
                {
                    "k": hold.reservation_key,
                    "a": row.id,
                    "d": reserve_delta * used,
                    "p": pending_delta * used,
                },
            )
            left -= used
        db.execute(
            text("""UPDATE budget_account SET reserved=reserved+:d,settled=settled+:s
              WHERE id=:a"""),
            {"d": reserve_delta * amount, "s": paid_delta * amount, "a": row.id},
        )
    return True


def reconcile(db, run, call, amount, metrics):
    """补记已持久化待核的调用。只接收计量项和本次确认的全额人民币成本，不发起调用。"""
    if (
        amount is None
        or type(metrics) is not dict
        or set(metrics) - METRICS
        or any(
            type(value) not in (int, float) or not 0 <= value < 10**15 for value in metrics.values()
        )
    ):
        raise ValueError("缺少确认金额或计量字段无效")
    with db.begin_nested():
        accounts(db, run)
        invocation = _call(db, run.id, call)
        if not invocation:
            raise Problem(404)
        identifier = invocation.call_key
        if invocation.usage and invocation.usage != metrics:
            raise Problem(409, "KEY_CONFLICT")
        if not db.scalar(
            text("""SELECT 1 FROM usage_entry
                WHERE run_id=:r AND call_id=:c AND event='pending'"""),
            {"r": run.id, "c": identifier},
        ):
            raise Problem(409, "STATE_CONFLICT")
        charged = adjust(db, run, f"confirm:{identifier}", "confirm", amount, identifier)
        if not invocation.usage and metrics:
            db.execute(
                text("""UPDATE invocation_log SET usage=:metrics
                     WHERE run_id=:r AND call_key=:call"""),
                {"metrics": Jsonb(metrics), "r": run.id, "call": identifier},
            )
        if _unconfirmed(db, run.id, identifier):
            adjust(db, run, f"clear:{identifier}", "clear", call=identifier)
        for meter, qty in metrics.items():
            entry(
                db, run.id, f"{identifier}:{meter}", "usage", call=identifier, meter=meter, qty=qty
            )
        return charged


def reverse(db, run, entry_id):
    rows = accounts(db, run)
    original = db.execute(
        text("""SELECT * FROM usage_entry WHERE id=:id AND run_id=:r
                  AND event IN ('settle','confirm')"""),
        {"id": entry_id, "r": run.id},
    ).first()
    if not original:
        raise Problem(404)
    if not entry(
        db,
        run.id,
        "reverse:" + str(entry_id),
        "reverse",
        -original.amount,
        original.call_id,
        reversal=entry_id,
    ):
        return False
    for row in rows:
        db.execute(
            text("UPDATE budget_account SET settled=settled-:q WHERE id=:id"),
            {"q": original.amount, "id": row.id},
        )
    return True


# 一个 SQL 快照同时读出当前主办任期内的预算与明细。单独关联调用，避免一条
# 调用的多个计量项重复累加耗时、金额或整个账户的余额。
USAGE_SQL = text("""
    SELECT r.id AS run_id,r.firm_id,r.case_id,r.sample,a.period_key,a.ceiling,
           a.reserved,a.settled,
           (SELECT coalesce(sum(h.pending),0) FROM budget_hold h
              WHERE h.account_id=a.id AND h.run_id=r.id) AS pending,
           (SELECT jsonb_agg(jsonb_build_object(
              'id',u.id,'call_id',u.call_id,'event',u.event,'amount',u.amount::text,
              'quantity',u.quantity::text,'meter',u.meter,'occurred_at',u.occurred_at,
              'reversal_of',u.reversal_of))
             FROM usage_entry u WHERE u.run_id=r.id) AS entries,
           (SELECT jsonb_agg(jsonb_build_object(
              'call_id',i.call_key,'attempt_id',i.attempt_id,'unit_id',i.unit_id,
              'result_id',result.id,'mode',i.mode,'stage',unit.stage,
              'model',i.model,'capability',i.capability,'outcome',i.outcome,
              'sent_at',i.sent_at,'finished_at',i.finished_at,'elapsed_ms',i.elapsed_ms,
              'component_id',v.id,'version',v.version,'environment',v.environment,
              'effective_at',v.effective_at,'provider',v.tariff->>'provider',
              'unit',v.tariff->>'unit','currency',v.tariff->>'currency','rate',v.tariff->>'rate')
              ORDER BY i.sent_at,i.call_key)
             FROM invocation_log i JOIN component_version v ON v.id=i.component_id
               JOIN work_unit unit ON unit.id=i.unit_id AND unit.run_id=i.run_id
               LEFT JOIN work_result result ON result.id=unit.accepted_result_id
                 AND result.attempt_id=i.attempt_id AND result.unit_id=i.unit_id
             WHERE i.run_id=r.id) AS calls
      FROM ai_run r JOIN budget_account a ON a.run_id=r.id AND a.level='task'
               AND a.firm_id=r.firm_id AND a.case_id=r.case_id AND a.currency='CNY'
               AND r.sample IS DISTINCT FROM 'evidence-lab'
               AND a.period_key=to_char(r.created_at,'YYYY-MM')
          JOIN case_member m ON m.firm_id=r.firm_id AND m.case_id=r.case_id AND m.id=r.member_id
          JOIN case_file c ON c.id=r.case_id AND c.firm_id=r.firm_id AND c.lead_id=m.membership_id
          JOIN firm_member f ON f.id=m.membership_id AND f.firm_id=r.firm_id AND f.id=r.actor_id
          JOIN account actor ON actor.id=f.account_id
          JOIN firm org ON org.id=r.firm_id
     WHERE r.sample IS NOT NULL AND r.firm_id=:f AND r.case_id=:c AND r.member_id=:m
        AND r.active AND r.expires_at>statement_timestamp() AND m.active AND m.is_lead
        AND f.can_lead AND f.active AND actor.active AND org.active AND c.status='办理中'
     ORDER BY r.created_at,r.id
""")


def usage(db, firm_id, case_id, member_id):
    tasks, entries, calls = [], [], []
    sums = {"settled": ZERO, "pending": ZERO, "reserved": ZERO}
    by_mode = {}
    for row in db.execute(USAGE_SQL, {"f": firm_id, "c": case_id, "m": member_id}):
        scope = {
            "firm_id": str(row.firm_id),
            "case_id": str(row.case_id),
            "run_id": str(row.run_id),
            "period_key": row.period_key,
        }
        for field in sums:
            sums[field] += getattr(row, field)
        tasks.append(
            {
                **scope,
                "ceiling": format(row.ceiling, ".6f"),
                "available": format(row.ceiling - row.settled - row.reserved, ".6f"),
                "warning": warning(row),
                **{field: format(getattr(row, field), ".6f") for field in sums},
            }
        )
        by_call = {item["call_id"]: item for item in row.calls or []}
        measured = {}
        for item in row.entries or []:
            if item["event"] == "usage":
                measured.setdefault(item["call_id"], set()).add(item["meter"])
        for call in by_call.values():
            if call["mode"] == "local":
                fields = measured.get(call["call_id"], set())
                missing = {
                    name: "本次未采集"
                    for name in ("rss_bytes", "batch_size", "peak_cuda_bytes")
                    if name not in fields
                }
                if not {"cpu", "cuda"} & fields:
                    missing["device"] = "未记录运行设备"
                elif "cuda" not in fields and "peak_cuda_bytes" not in fields:
                    missing["peak_cuda_bytes"] = "本次仅使用 CPU"
                call["unavailable"] = missing
            calls.append({**scope, **call})
            by_mode.setdefault(call["mode"], ZERO)
        for item in row.entries or []:
            call = by_call.get(item["call_id"], {})
            # V0.5 案件入口仅允许合成演算及本地任务，独立的探测库不参与任何案件汇总。
            mode = call.get("mode", "local" if row.sample == "local" else "simulation")
            entries.append({**scope, **item, "mode": mode, "model": call.get("model")})
            if item["event"] in ("settle", "confirm", "reverse"):
                by_mode[mode] = by_mode.get(mode, ZERO) + Decimal(item["amount"])
    entries.sort(key=lambda item: (item["occurred_at"], item["id"]))
    return {
        "currency": "CNY",
        "tasks": tasks,
        "entries": entries,
        "calls": calls,
        **{key: format(value, ".6f") for key, value in sums.items()},
        "settled_by_mode": {key: format(value, ".6f") for key, value in by_mode.items()},
        "unavailable": {"question_round": "尚未接入问答业务"},
        "adoption": {
            "status": "not_connected",
            "cost_per_finding": None,
            "reason": "尚未接入律师采纳记录",
        },
    }
