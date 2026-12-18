import hashlib
import hmac
import json
from uuid import UUID, uuid4

from sqlalchemy import text

from .credentials import hasher, matches
from .protocol import Problem, audit, timestamp, token

IDLE, ABSOLUTE, LOCK = 1800, 43200, 900
DUMMY = hasher.hash(token())
IDENTITY = """
 SELECT a.id AS account_id, a.display_name, a.session_epoch, m.id AS membership_id,
        m.role, m.can_lead, m.firm_id, f.name AS firm_name,
        a.active AND m.active AND f.active AND c.enabled AS enabled,
        c.password_hash,c.version,c.failures,
        extract(epoch FROM c.locked_until) AS locked
 FROM account a JOIN credential c ON a.id=c.account_id
 JOIN firm_member m ON m.account_id=a.id JOIN firm f ON f.id=m.firm_id
 """


def identify(ctx, where, **params):
    return ctx.db.execute(
        text(IDENTITY + " WHERE " + where + " FOR UPDATE OF c"), params
    ).one_or_none()


def csrf(ctx, expected):
    supplied = ctx.request.headers.get("X-CSRF-Token", "")
    if not expected or not supplied.isascii() or not hmac.compare_digest(expected, supplied):
        audit(ctx.db, ctx.rid, "csrf", "invalid")
        raise Problem(403)


def bootstrap(ctx):
    if ctx.cache.exists(ctx.prefix + "session:" + ctx.sid):
        return {"csrf_token": session(ctx)["csrf_token"]}
    prior = ctx.cache.get(ctx.prefix + "pre:" + ctx.sid)
    if prior:
        return {"csrf_token": prior}
    sid, proof = token(), token()
    ctx.cache.set(ctx.prefix + "pre:" + sid, proof, ex=900)
    ctx.cookie = sid, 900
    return {"csrf_token": proof}


def deny(ctx, row, event, reason, status=401):
    audit(ctx.db, ctx.rid, event, reason, row)
    raise Problem(status)


def limited(ctx, row):
    if row.locked and row.locked > ctx.rt.now():
        deny(ctx, row, "limit", "locked", 429)


def failure(ctx, row, event):
    count = 1 if row.locked else row.failures + 1
    deadline = ctx.rt.now() + LOCK if count >= 5 else None
    ctx.db.execute(
        text("""UPDATE credential SET failures=:n,locked_until=to_timestamp(:until)
                      WHERE account_id=:id"""),
        {"id": row.account_id, "n": count, "until": deadline},
    )
    if deadline:
        deny(ctx, row, "limit", event, 429)
    deny(ctx, row, event, "invalid")


def login(ctx, body):
    pre = ctx.prefix + "pre:" + ctx.sid
    csrf(ctx, ctx.cache.get(pre))
    key = body.login_key.strip().lower()
    row = identify(ctx, "a.login_key=:key", key=key)
    if not row:
        matches(DUMMY, body.password)
        # 未知账号也使用一致的 5 次限制。键只保留登录名摘要。
        cache_key = ctx.prefix + "miss:" + hashlib.sha256(key.encode()).hexdigest()
        count = ctx.cache.eval(
            """
            local n=tonumber(redis.call('get',KEYS[1]) or '0')
            if n<5 then n=redis.call('incr',KEYS[1]) end
            if n==1 then redis.call('expire',KEYS[1],86400) end
            if n==5 and redis.call('ttl',KEYS[1])>900 then redis.call('expire',KEYS[1],900) end
            return n""",
            1,
            cache_key,
        )
        deny(ctx, None, "limit" if count >= 5 else "login", "invalid", 429 if count >= 5 else 401)
    limited(ctx, row)
    if not matches(row.password_hash, body.password) or not row.enabled:
        failure(ctx, row, "login")
    ctx.db.execute(
        text("""UPDATE credential SET failures=0,locked_until=NULL WHERE account_id=:id"""),
        {"id": row.account_id},
    )
    return issue(ctx, row, pre=pre)


def summary(row, session):
    expires = min(session["created"] + ABSOLUTE, session["last"] + IDLE)
    return {
        "account_id": str(row.account_id),
        "membership_id": str(row.membership_id),
        "role": row.role,
        "csrf_token": session["csrf"],
        "expires_at": timestamp(expires),
    }


def remove(ctx, key, session):
    with ctx.cache.pipeline() as pipe:
        pipe.delete(key)
        pipe.zrem(session["index"], key)
        pipe.execute()


def issue(ctx, row, *, pre=None):
    now, sid = ctx.rt.now(), token()
    key = ctx.prefix + "session:" + sid
    index = f"{ctx.prefix}devices:{row.account_id}:{row.version}:{row.session_epoch}"
    data = {
        "uid": str(row.account_id),
        "mid": str(row.membership_id),
        "firm": str(row.firm_id),
        "role": row.role,
        "created": now,
        "last": now,
        "version": row.version,
        "epoch": row.session_epoch,
        "device": str(uuid4()),
        "index": index,
        "csrf": token(),
    }
    # 同账号操作还持有 PostgreSQL 凭据行锁，索引与会话在 Redis 内一起生效。
    accepted = ctx.cache.eval(
        """
        if ARGV[5]=='login' and redis.call('exists',KEYS[3])==0 then return -1 end
        redis.call('zremrangebyscore',KEYS[1],'-inf',ARGV[1])
        for _,key in ipairs(redis.call('zrange',KEYS[1],0,-1)) do
          if redis.call('exists',key)==0 then redis.call('zrem',KEYS[1],key) end
        end
        if redis.call('zcard',KEYS[1])>=3 then return 0 end
        redis.call('set',KEYS[2],ARGV[2],'EX',ARGV[3])
        redis.call('zadd',KEYS[1],tonumber(ARGV[1])+tonumber(ARGV[3]),KEYS[2])
        redis.call('expire',KEYS[1],ARGV[4])
        if ARGV[5]=='login' then redis.call('del',KEYS[3]) end
        return 1""",
        3,
        index,
        key,
        pre or key,
        now,
        json.dumps(data),
        IDLE,
        ABSOLUTE,
        "login" if pre else "rotate",
    )
    if accepted == -1:
        deny(ctx, row, "login", "expired", 403)
    if not accepted:
        deny(ctx, row, "limit", "devices", 409)
    ctx.new_session = key, data
    ctx.cookie = sid, ABSOLUTE
    audit(ctx.db, ctx.rid, "login" if pre else "rotate", "signed_in", row, True)
    return summary(row, data)


def session(ctx, *, logout=False):
    key = ctx.prefix + "session:" + ctx.sid
    raw = ctx.cache.get(key)
    if not raw:
        raise Problem(401)
    data = json.loads(raw)
    if logout:
        csrf(ctx, data["csrf"])
    row = identify(ctx, "a.id=:uid AND m.id=:mid", uid=UUID(data["uid"]), mid=UUID(data["mid"]))
    data = json.loads(ctx.cache.get(key) or "null")
    if not data:
        raise Problem(401)
    now = ctx.rt.now()
    if (
        not row
        or not row.enabled
        or str(row.firm_id) != data["firm"]
        or row.version != data["version"]
        or row.session_epoch != data["epoch"]
        or now >= min(data["last"] + IDLE, data["created"] + ABSOLUTE)
    ):
        remove(ctx, key, data)
        deny(ctx, row, "revoke", "expired_or_changed")
    if logout:
        remove(ctx, key, data)
        ctx.cookie = "", 0
        audit(ctx.db, ctx.rid, "logout", "signed_out", row, True)
        return {"signed_out": True}
    ctx.identity, ctx.record, ctx.session_key = row, data, key
    return dict(
        **summary(row, data),
        display_name=row.display_name,
        firm_id=str(row.firm_id),
        firm_name=row.firm_name,
    )


def touch(ctx):
    if ctx.request.headers.get("X-CaseAxis-Activity") != "user":
        return
    now, data = ctx.rt.now(), ctx.record
    expires = min(now + IDLE, data["created"] + ABSOLUTE)
    data["last"] = now
    if expires <= now or not ctx.cache.set(
        ctx.session_key, json.dumps(data), xx=True, ex=expires - now
    ):
        raise Problem(401)
    ctx.cache.zadd(data["index"], {ctx.session_key: expires})
