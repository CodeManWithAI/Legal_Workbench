"""短时、单次、绑定会话和确认内容的密码复核。"""

from .access import as_id
from .credentials import matches
from .operations import Operation, digest, fields, invalid
from .protocol import Problem, audit, timestamp, token

TTL = 120
LIMIT = 900


def binding(op):
    return digest(
        [
            op.ctx.sid,
            op.action,
            op.path,
            str(op.key),
            op.hash,
            op.ctx.request.headers.get("If-Match"),
        ]
    )


def check_target(op):
    if op.action in ("grant", "handover"):
        if op.target != op.cid:
            invalid()
    elif op.action in ("confirm", "revoke"):
        if not op.query(
            "SELECT 1 FROM case_grant WHERE id=:target AND firm_id=:firm AND case_id=:cid"
        ).scalar():
            raise Problem(404)
    elif op.action == "remove":
        if not op.query("""SELECT 1 FROM case_member WHERE id=:target AND firm_id=:firm
                          AND case_id=:cid AND active AND NOT is_lead""").scalar():
            raise Problem(404)
    else:
        invalid()


def verify(ctx, body):
    fields(body, ("action", "target_id", "case_id", "password", "payload"))
    action = body["action"]
    if action not in ("grant", "handover", "revoke", "confirm", "remove") or not isinstance(
        body["payload"], dict
    ):
        invalid()
    password = body["password"]
    if not isinstance(password, str) or not 1 <= len(password) <= 512:
        invalid()
    op = Operation(ctx, action, body["payload"])
    try:
        op.bind(as_id(body["case_id"]), as_id(body["target_id"]))
        check_target(op)
        actor = ctx.identity
        counter = ctx.prefix + "review-fail:" + str(actor.account_id)
        if int(ctx.cache.get(counter) or "0") >= 5 or actor.locked and actor.locked > ctx.rt.now():
            raise Problem(429, "STEP_LIMITED")
        if not matches(actor.password_hash, password):
            fails = ctx.cache.eval(
                """local n=redis.call('incr',KEYS[1])
                redis.call('expire',KEYS[1],ARGV[1]) return n""",
                1,
                counter,
                LIMIT,
            )
            if fails >= 5:
                raise Problem(429, "STEP_LIMITED")
            raise Problem(403, "PASSWORD_INVALID")
        ctx.cache.delete(counter)
        proof = token()
        ctx.cache.set(ctx.prefix + "review:" + digest(proof), binding(op), ex=TTL)
        audit(ctx.db, ctx.rid, "step-up", "verified", actor, True)
        return {"proof": proof, "expires_at": timestamp(ctx.rt.now() + TTL)}
    except Problem as exc:
        if hasattr(ctx, "identity"):
            audit(ctx.db, ctx.rid, "step-up", "denied", ctx.identity)
            op.action = "review-" + action
            op.record(error=exc)
        raise


def consume(op):
    proof = op.ctx.request.headers.get("X-Step-Up")
    if not proof or op.ctx.cache.getdel(op.ctx.prefix + "review:" + digest(proof)) != binding(op):
        raise Problem(403, "DENIED")
