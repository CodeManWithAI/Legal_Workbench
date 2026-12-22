"""北大法宝个人绑定与出站白名单。只有平台可核验保障才能用于赠分授权。"""

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from uuid import UUID

from cryptography.fernet import InvalidToken

from .operations import digest
from .protocol import Problem
from .runtime import ROOT

TOPICS = (
    "民间借贷，借据金额与实际交付不一致",
    "民间借贷，出借款项交付与举证责任",
    "民间借贷，利息约定及逾期利息",
    "民间借贷，转账性质与借贷合意",
    "民间借贷，还款抵扣顺序",
    "民间借贷，保证责任与保证期间",
    "民间借贷，诉讼时效与催收",
    "买卖合同，货款支付与履行抗辩",
    "劳动争议，解除劳动合同与经济补偿",
    "建设工程，工程价款与结算",
    "房屋租赁，租金支付与合同解除",
)
REGIONS = [
    "全国",
    "北京",
    "上海",
    "天津",
    "重庆",
    "河北",
    "山西",
    "辽宁",
    "吉林",
    "黑龙江",
    "江苏",
    "浙江",
    "安徽",
    "福建",
    "江西",
    "山东",
    "河南",
    "湖北",
    "湖南",
    "广东",
    "海南",
    "四川",
    "贵州",
    "云南",
    "陕西",
    "甘肃",
    "青海",
    "内蒙古",
    "广西",
    "西藏",
    "宁夏",
    "新疆",
]
BLOCKED = "未核实赠分来源、单次扣分上限或零付费保障。可复制检索词，前往官网人工查询。"


@dataclass(frozen=True)
class Binding:
    tag: str = ""
    token: str = field(default="", repr=False)
    state: str = "未配置"
    reason: str = "未绑定本人北大法宝服务。可在本地预览条件或登记公开引用。"


def binding(op):
    if os.getenv("CASEAXIS_LEGAL_MCP") != "enabled":
        return Binding(reason="工作台未开启北大法宝连接。可在本地预览条件或登记公开引用。")
    return personal_binding(op.ctx.rt, op.scope["uid"], op.scope["mid"], op.scope["firm"])


def personal_binding(rt, uid, mid, firm):
    """供已鉴权的案件操作或本人在本机明确发起的余额核对使用。"""
    path = ROOT / ".local" / "pkulaw" / (str(mid) + ".bin")
    try:
        doc = json.loads(rt.cipher.decrypt(path.read_bytes()))
        if (
            doc["db"] != rt.db.url.database
            or UUID(doc["firm"]) != firm
            or UUID(doc["member"]) != mid
            or UUID(doc["account"]) != uid
            or doc["permitted"] is not True
            or not doc["token"]
        ):
            return Binding(state="未授权", reason="本人授权或绑定范围不匹配。")
        return Binding(digest([doc["token"], doc["binding"]]), doc["token"], "积分受阻", BLOCKED)
    except FileNotFoundError:
        return Binding()
    except (OSError, InvalidToken, ValueError, KeyError, TypeError, AttributeError):
        return Binding(state="未授权", reason="绑定不可用，请重新核实本人授权。")


def prepare(body):
    from . import pkulaw

    if (
        set(body) != {"kind", "topic", "region", "as_of", "limit", "level"}
        or body["kind"] not in ("law", "case")
        or body["topic"] not in TOPICS
        or body["region"] not in REGIONS
        or body["level"] != "L1"
        or type(body["limit"]) is not int
        or not 1 <= body["limit"] <= 10000
    ):
        raise Problem(422, "BAD_REFERENCE")
    try:
        d = date.fromisoformat(body["as_of"])
        if d.isoformat() != body["as_of"] or d > date.today() or d.year < 1900:
            raise ValueError()
    except (ValueError, TypeError):
        raise Problem(422, "BAD_REFERENCE") from None
    query = body["topic"].replace("，", " ")
    if body["kind"] == "case" and body["region"] != "全国":
        query += " " + body["region"]
    return query, pkulaw.prepare(body["kind"], query)


@dataclass(frozen=True)
class Quote:
    account: str
    version: str
    price: int
    gifts: int
    expires: datetime
    case_limit: int
    purchased: int
    enforced: bool
    no_fallback: bool
    no_overdraft: bool
    authorized: bool


def verified_quote(bound, prepared):
    # 官方可读总余额没有批次、消费路径、价格锁定信息。不得由环境变量、表单或截图补造。
    return None


def check_quote(op, bound, prepared, cap, exclude=None):
    if not bound.token:
        return bound.state, bound.reason, None, None
    proof = verified_quote(bound, prepared)
    if not isinstance(proof, Quote):
        return "积分受阻", BLOCKED, None, None
    if proof.authorized is not True:
        return "未授权", "未核实个人应用内检索与展示许可。", None, None
    if not (
        proof.account
        and proof.version
        and proof.expires.tzinfo
        and all(
            type(x) is int and 0 <= x < 2**31
            for x in (proof.price, proof.case_limit, proof.gifts, proof.purchased)
        )
        and proof.price > 0
        and proof.no_fallback is True
        and proof.no_overdraft is True
        and (proof.enforced is True or proof.purchased == 0)
    ):
        return "积分受阻", BLOCKED, None, None
    tag = digest(proof.account)
    op.query("SELECT pg_advisory_xact_lock(hashtextextended(:account,0))", account=tag)
    usage = op.query(
        """SELECT coalesce(sum(held),0) AS frozen,
        coalesce(sum(coalesce(spent,held)) FILTER(WHERE case_id=:cid AND firm_id=:firm),0) AS used
        FROM legal_request WHERE account_tag=:account AND id IS DISTINCT FROM CAST(:exclude AS uuid)""",
        account=tag,
        exclude=exclude,
    ).one()
    remaining = max(0, min(proof.gifts - usage.frozen, proof.case_limit - usage.used))
    if proof.expires <= datetime.now(UTC):
        return "积分受阻", "赠分已到期。", proof, 0
    if proof.price > min(cap, remaining):
        return "积分受阻", "有效赠分、本案余额或本次上限不足。", proof, int(remaining)
    return "待确认", "仅使用已核实的赠分，购买积分和现金上限均为零。", proof, int(remaining)


def filter_items(items, body):
    result = []
    day = body["as_of"]
    for item in items:
        if item.get("kind") != body["kind"]:
            continue
        review = "待核，请核对原文及地域"
        try:
            if body["kind"] == "law":
                since = date.fromisoformat(item["effective"])
                end = date.fromisoformat(item["expires"]) if item.get("expires") else None
                if since > date.fromisoformat(day) or (end and end <= date.fromisoformat(day)):
                    review = "不在指定适用时点，须另查历史版本"
            elif date.fromisoformat(item["published"]) > date.fromisoformat(day):
                review = "裁判晚于指定时点，仅供对照"
        except (TypeError, ValueError, KeyError):
            review = "缺少时效信息，待核"
        result.append({**item, "review": review})
    return result
