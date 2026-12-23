"""对冻结范围做确定性核对。差额仅表示两处记载的数值差，不证明交付。"""

import re
from decimal import Decimal, localcontext

from . import argument_language as language
from . import argument_roles as roles

# 仅处理单一、明确且可精确到分的人民币数字。未识别的金额仍须律师查看原文。
_AMBIGUOUS = re.compile(
    r"美元|港元|日元|欧元|外币|美金|港币|日币|英镑|韩元|澳元|新台币|[€$£]|USD|HKD|JPY|EUR|GBP"
    r"|[零〇一二两三四五六七八九十百千壹贰叁肆伍陆柒捌玖拾佰仟][万亿萬億]?[元圆块]"
    r"|约为?\s*(?:人民币)?\s*\d|大概|左右|上下|以上|以下|不足|超过|至少|至多|不低于|不高于"
    r"|\d\s*(?:至|到|[-~—～])\s*\d|[元圆块]\s*\d+\s*[角分]",
    re.IGNORECASE,
)
_ALIAS = re.compile(r"(?<![a-zA-Z0-9_])([FEL]\d{2,3})(?:\.\d+)?(?![a-zA-Z0-9_])")
_NUMBER = re.compile(r"(?:编号|交易号|流水号)[：:\s]*[A-Za-z0-9_-]+(?=[，,\s])")
_ATTRIBUTION = re.compile(
    r"(?<![a-zA-Z0-9_])([FE]\d{2,3}(?:\.\d+)?)\s*(?:载明|记载|显示|记录|标注|注明|写明|为|[:：])"
    r"\s*(?:金额|本金|款项)?\s*(?:为|是|人民币|[:：])?\s*$"
)
_RULE = re.compile(
    r"(《[^》\n]+》)\s*(第[一二三四五六七八九十百千万〇零\d]+条(?:之[一二三四五六七八九十\d]+)?)"
)
_ARTICLE = re.compile(r"第[一二三四五六七八九十百千万〇零\d]+条(?:之[一二三四五六七八九十\d]+)?")
_SAME = re.compile(r"同一笔|同一交易|同笔交易|同一流水")
_QUALIFIED = re.compile(r"不|无|未|待核|存疑|否|如果|可能|假设|疑问|误认|错误|尚缺|[?？]")
_FIELDS = ("text", "impact", "condition", "alternative", "gap", "reason", "repair")


def _amount(text):
    """只将有明确货币单位的唯一金额用于自动计算。"""
    text = _NUMBER.sub("", text)
    matches = roles.MONEY.finditer(text)
    match = next(matches, None)
    if not match or next(matches, None) or _AMBIGUOUS.search(text):
        return None
    if not match[0].endswith(("元", "圆", "块")):
        return None
    if re.search(r"\d[.,，]?\s*$", text[: match.start()]):
        return None
    raw = match[1].replace(",", "").replace("，", "")
    if len(raw) > 20:
        return None
    amount = roles.money_value(match)
    if amount <= 0 or amount != amount.quantize(Decimal("0.01")):
        return None
    return amount


def differences(context):
    """同一要件只取唯一一对证据，排除事实摘要、法源及正反重复引用。"""
    with localcontext() as decimal_context:
        decimal_context.prec = 32
        amounts = {
            s["alias"]: _amount(s["text"])
            for s in context["sources"]
            if s["kind"] in ("evidence", "unit")
        }
        result = []
        for row in context["rows"]:
            refs = list(dict.fromkeys(row["support"] + row["counter"]))
            if len(refs) != 2:
                continue
            first, second = (amounts.get(k) for k in refs)
            if first is None or second is None or first == second:
                continue
            result.append(
                {
                    "element": row["alias"],
                    "refs": refs,
                    "difference_yuan": format(abs(first - second), ".2f"),
                    "status": "pending_verification",
                }
            )
            if len(result) == 20:
                break
        return result


def _elements(context, record):
    """回应与质疑沿服务端目标回到原要件。预读和审查以本条所引材料为限。"""
    parts = {p["key"]: p for p in context["parts"]}
    keys = record.get("parts", [])
    if "target" in record:
        keys = [record["target"]]
    elements = {record["element"]} if "element" in record else set()
    for key in keys:
        part = parts.get(key)
        for _ in range(2):
            if not part or "target" not in part:
                break
            part = parts.get(part["target"])
        if part and "element" in part:
            elements.add(part["element"])
    return elements


def allowed_differences(context, record, refs):
    with localcontext() as decimal_context:
        decimal_context.prec = 32
        elements = _elements(context, record)
        return {
            Decimal(pair["difference_yuan"])
            for pair in differences(context)
            if (not elements or pair["element"] in elements)
            and all(k in refs and _amount(refs[k]) is not None for k in pair["refs"])
        }


def distinct_pairs(pairs):
    """同一对原件可以关联多个要件。相同数值的不同原件不可合并。"""
    by_refs = {}
    for pair in pairs:
        by_refs.setdefault(frozenset(pair["refs"]), pair)
    return by_refs


def stated_differences(text):
    """按出现顺序保留每个明确标注待核的差额，重复出现也计入。"""
    return [
        roles.money_value(match)
        for sentence in re.split(r"[。！？!?；;\n]", text)
        for match in roles.MONEY.finditer(sentence)
        if language.gap_status(sentence, match) == "qualified"
    ]


def _gap_mentions_difference(record):
    """已核过每个数的出处。只有明确标作差额或只能由相减得到的金额才算数值差。"""
    if not roles.MONEY.search(record.gap):
        return False
    original = {amount for ref in record.refs for amount in roles._money(ref.quote)}
    return any(
        language.gap_status(sentence, match) is not None or roles.money_value(match) not in original
        for sentence in re.split(r"[。！？!?；;\n]", record.gap)
        for match in roles.MONEY.finditer(sentence)
    )


def validate_preread(context, records, uncovered):
    """逐条核对通过后再查预读覆盖。仅完整的金额原句和明确待核的正文能满足要求。"""
    expected = distinct_pairs(differences(context))
    if not expected:
        return
    required = {pair for pair in expected if pair.isdisjoint(uncovered)}
    seen = set()
    for index, record in enumerate(records):
        stated = stated_differences(record.text)
        if not stated:
            # 缺口里的数字不能代替独立核对，也不能在另一条意见重复发布差额。
            if _gap_mentions_difference(record):
                raise roles.PrereadError("GAP_MIXED", index)
            continue
        pair = frozenset(ref.alias for ref in record.refs)
        if len(set(stated)) > 1 or pair not in required:
            raise roles.PrereadError("GAP_MIXED", index)
        if pair in seen or len(stated) > 1:
            raise roles.PrereadError("GAP_REPEATED", index)
        if stated[0] != Decimal(expected[pair]["difference_yuan"]):
            raise roles.PrereadError("GAP_EVIDENCE", index)
        seen.add(pair)
    if required - seen:
        raise roles.PrereadError("GAP_MISSING")


def check_record(context, record, catalog=None):
    """完整角色校验后的补充检查。能定位的矛盾转人工，未知依据拒收，诊断不含正文。"""
    cited = {r["alias"]: r for r in record["refs"]}
    refs = {k: r["quote"] for k, r in cited.items()}
    available = {s["alias"] for s in context["sources"]}
    serials = {
        serial
        for k, quote in refs.items()
        if k.startswith("E")
        for serial in roles._SERIAL.findall(quote)
    }
    by_source = {k: roles._money(quote) for k, quote in refs.items()}
    amounts = set().union(*by_source.values())
    allowed = None
    review = False
    for name in _FIELDS:
        text = record.get(name, "")
        if not text:
            continue
        laws = [quote for k, quote in refs.items() if k.startswith("L")]
        for title, article in _RULE.findall(text):
            if not any(title in quote and article in _ARTICLE.findall(quote) for quote in laws):
                raise roles.GroundingError(name, "LAW")
        for article in _ARTICLE.findall(text):
            if not any(article in _ARTICLE.findall(quote) for quote in refs.values()):
                raise roles.GroundingError(name, "ARTICLE")
        if not set(roles._SERIAL.findall(text)) <= serials:
            raise roles.GroundingError(name, "SERIAL")
        for quoted in re.findall(r'"([^"]+)"', text):
            if not any(
                quoted.rstrip("。！？!?") == quote.rstrip("。！？!?") for quote in refs.values()
            ):
                raise roles.GroundingError(name, "QUOTE")
        for mention in _ALIAS.finditer(roles._SERIAL.sub("", text)):
            label, alias = mention[0], mention[1]
            if alias not in available:
                raise roles.GroundingError(name, "SOURCE")
            if alias not in cited:
                review = True
            if label != alias:
                if not catalog or label not in catalog:
                    raise roles.GroundingError(name, "SENTENCE")
                span = catalog[label]
                if alias in cited and not (
                    cited[alias]["start"] <= span["start"] and span["end"] <= cited[alias]["end"]
                ):
                    review = True
        for sentence in re.split(r"(?<=[。！？!?；;\n])", text):
            if len(serials) > 1 and _SAME.search(sentence) and not _QUALIFIED.search(sentence):
                review = True
            for match in roles.MONEY.finditer(sentence):
                amount = roles.money_value(match)
                state = language.gap_status(sentence, match)
                if amount in amounts and state is None:
                    association = _ATTRIBUTION.search(sentence[: match.start()])
                    if association:
                        label = association[1]
                        linked = by_source.get(label, set())
                        if "." in label and catalog and label in catalog:
                            linked = roles._money(catalog[label]["quote"])
                        if amount not in linked:
                            review = True
                    continue
                if allowed is None:
                    allowed = allowed_differences(context, record, refs)
                if amount not in allowed:
                    raise roles.GroundingError(name, "GAP_EVIDENCE")
                if state in (None, "missing") and not (
                    name == "gap" and language.gap_request(sentence, match)
                ):
                    raise roles.GroundingError(name, "GAP_QUALIFIER")
                if (
                    language.performance_status(sentence.rstrip("。！？!?；;\n"), ())
                    == "unsupported"
                ):
                    raise roles.GroundingError(name, "GAP_PERFORMANCE")
    return "REVIEW_LINK" if review else None
