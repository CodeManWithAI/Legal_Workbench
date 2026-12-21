"""Transparent source-bound proposals. Nothing in this file determines facts."""

from __future__ import annotations

import re
from decimal import Decimal

from protocol import Rejected

AMOUNT = r"[+-]?(?:\d{1,3}(?:[,，]\d{3})+|\d{1,30})(?:\.\d{1,10})?\s*[万亿]?"
PATTERNS = [
    (
        "AMOUNT",
        "金额",
        r"(?:人民币|[¥￥]|(?:借款金额|借款|欠款|金额|转账|偿还|支付|本金|余额)[为共计：:\s]*)\s*("
        + AMOUNT
        + r"(?:元|圆)?)",
    ),
    (
        "AMOUNT",
        "金额",
        r"(?<![\d.，,])("
        + AMOUNT
        + r"[元圆]|[+-]?\d{1,30}(?:\.\d{1,10})?[万亿])(?!\d)",
    ),
    ("DATE", "日期", r"(?<!\d)(\d{4}[年./-]\d{1,2}[月./-]\d{1,2}日?)(?!\d)"),
    (
        "RELATIVE_DATE",
        "相对时间",
        r"(下个?月|上个?月|前天|昨天|明天|后天|今天|下周[一二三四五六日]?)",
    ),
    (
        "PERSON",
        "主体",
        r"(?:借款人|出借人|收款人|付款人|债权人|债务人|甲方|乙方|发函人|接收人|收件人|原告|被告)\s*[：:]?\s*([\u3400-\u9fff·]{2,24})(?=[，。、：:,；;（(\s]|$)",
    ),
    ("PERSON", "主体", r"([\u3400-\u9fff]某[甲乙丙丁某]?)"),
    (
        "ORG",
        "机构",
        r"(?:^|[，、。：:\s])([\u3400-\u9fffa-zA-Z0-9]{2,28}(?:有限公司|事务所|合作社|分公司|分行|支行))",
    ),
    ("ACCOUNT", "账号", r"(?:账号|账户|卡号|帐号)\s*[：:]?\s*([\d*]{4,40})"),
    (
        "REFERENCE",
        "交易编号",
        r"(?:交易流水号|流水号|交易单号|交易编号)\s*[：:]?\s*([A-Za-z0-9_-]{4,80})",
    ),
    ("INTEREST", "利率", r"((?:年|月|日)?利率[：:为\s]*\d{1,3}(?:\.\d{1,8})?[%％‰])"),
    (
        "TERM",
        "期限",
        r"((?:借款期限|履行期限|还款期限|到期日)\s*[：:为]?\s*[^，。；\r\n]{1,72})",
    ),
    ("PURPOSE", "事由", r"(?:事由|用途|摘要)\s*[：:]\s*([^，。；\r\n]{1,72})"),
    (
        "CLAUSE",
        "约定或要求",
        r"((?:违约责任|付款义务|履行义务|还款约定|还款方式|请于|限你|要求贵司|应当|应在)[^。；\r\n]{1,180})",
    ),
    ("CORRECTION", "更正", r"(更正为|应为|实际上|说错了|写错了|改为)"),
    (
        "NEGATION",
        "否定词",
        r"(并未|从未|没有|否认|不曾|未收到|未还|未付|不是|无需|不欠|不予|不承认)",
    ),
]
COMPILED = [(kind, label, re.compile(pattern)) for kind, label, pattern in PATTERNS]
EVENT = re.compile(
    r"(?:转账|借款|借给|借了|欠款|欠我|归还|还款|偿还|还你|收到|支付|付款|交付|收款|签订|催收|催款|结清|违约)"
)
TITLES = re.compile(
    r"(?:^|[\s《])((?:民间)?借款合同|借款协议|借条|欠条|(?:银行)?转账凭证|转账回单|收据|收条|催款函|催告函|律师函|(?:[\u3400-\u9fff]{2,12})?合同)(?:$|[\s》：:])"
)
LABELS = {
    "MESSAGE": "聊天记录",
    "TRANSACTION": "银行流水",
    "CELL": "表格",
    "TEXT": "正文",
    "OCR": "图片文字",
    "HEADING": "标题",
}


def monetary(raw):
    value = re.sub(r"[,\s，元圆￥¥]", "", raw)
    if not re.fullmatch(r"[+-]?\d{1,30}(?:\.\d{1,10})?[万亿]?", value):
        return None
    factor = {"万": 4, "亿": 8}.get(value[-1], 0)
    if factor:
        value = value[:-1]
    number = Decimal(value)
    if len(number.as_tuple().digits) > 26:
        return None
    return format(number.scaleb(factor), "f")


def propose(unit, kind, label, start, end, **meta):
    text = unit["text"]
    if not 0 <= start < end <= len(text):
        raise Rejected("候选内容与原文范围不符")
    if len(unit["candidates"]) >= 256:
        raise Rejected("单段候选过多，请拆分原文")
    unit["candidates"].append(
        dict(
            kind=kind, label=label, value=text[start:end], start=start, end=end, **meta
        )
    )


def annotate(out, ext):
    from statements import transactions

    transactions(out)
    logical = 0
    for unit in out.units:
        text = unit["text"]
        q = unit["quality"]
        q.update(
            file_type=ext.upper(),
            content_type=LABELS.get(unit["kind"], "其他"),
            rule_version="local-1",
        )
        if unit["kind"] == "TRANSACTION":
            continue
        title = TITLES.search(text[:96])
        if title:
            q["content_type"] = title[1]
            propose(unit, "DOCUMENT", "材料类型", *title.span(1))
        if title or unit["kind"] == "HEADING":
            logical += 1
            start, end = title.span(1) if title else (0, min(len(text), 120))
            propose(unit, "SPLIT", "建议起点", start, end, group=logical)
        q["group"] = max(logical, 1)
        seen = set()
        for kind, label, pattern in COMPILED:
            for m in pattern.finditer(text):
                start, end = m.span(1)
                if (kind, start, end) in seen:
                    continue
                seen.add((kind, start, end))
                extra = {}
                if kind == "AMOUNT":
                    extra.update(normalized=monetary(m[1]))
                elif kind in {"DATE", "RELATIVE_DATE"}:
                    prefix = text[max(0, start - 10) : start]
                    if re.search(
                        "记录时间|记录日期|打印日期|录入时间|制单时间", prefix
                    ):
                        extra["role"] = "recorded"
                    elif kind == "RELATIVE_DATE":
                        extra.update(role="relative", basis=q.get("recorded_time"))
                    elif re.search(
                        r"交易时间|交易日期|发生时间|发生日期|转账日期|签订日期", prefix
                    ):
                        extra["role"] = "event"
                    else:
                        extra["role"] = "undetermined"
                propose(unit, kind, label, start, end, **extra)
        for sentence in re.finditer(r"[^。！？；\r\n]+", text):
            match = EVENT.search(sentence[0])
            if not match:
                continue
            start = sentence.start() + match.start()
            propose(unit, "EVENT", "事件", start, start + len(match[0]))
            propose(unit, "ASSERTION", "原文说法", *sentence.span())
        if q.get("sender"):
            # A sender is source metadata, not a name extracted from body text.
            q["identity_status"] = "candidate"
        if (
            q.get("confidence") is not None
            and q["confidence"] < 0.95
            and any(
                c["kind"] in {"AMOUNT", "DATE", "ACCOUNT", "PERSON", "NEGATION"}
                for c in unit["candidates"]
            )
        ):
            out.issue(
                "KEY_REVIEW",
                "关键字段的识别值需对照原文核实",
                "SERIOUS",
                unit["location"],
            )
