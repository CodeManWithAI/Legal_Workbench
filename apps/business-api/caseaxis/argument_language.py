"""仅识别有明确作用范围的限定语。金额和引用仍由冻结材料校验。"""

import re

_GAP = r"(?:差额|差值|相差|差距|差异)"
_BEFORE = re.compile(_GAP + r"(?:为|是|计|共计|达|[:：])?(?:人民币)?$")
_AFTER = re.compile(r"^(?:的)?(?:差额|差值|差距|差异)(?![为是计达\d])")
_PENDING = re.compile(
    r"(?:尚|仍|还)?(?:有待|待|需(?:要)?|须|应(?:当)?)"
    r"(?:进一步|另行|继续|予以)?(?:核(?:实|查|对|验)?|查(?:明|证|清)?|确认|补证)"
    r"|(?:尚|仍)?(?:未明|未查明|未核实|存疑)"
)
_NEGATED = re.compile(r"无需|无须|不必|不再|并非|无待|不需|不应|不须|已经查明|已核实")

# 仅匹配缺口字段中的核查动作或差额标签，不给事实陈述补限定语。
_ACTION = re.compile(
    r"(?:尚|仍|还)?(?:需要?|须|应当?|有待|待|建议|请)?(?:进一步|另行|继续)?"
    r"(?:核实|核对|查明|查证|核查|调取|补充|补齐|提供|查找|缺少|缺乏|尚缺)"
    r"(?:该笔|这笔|有关|关于)?(?:差额|相差)?(?:人民币)?"
)
_OBJECT = re.compile(
    r"(?:的)?(?:差额|差额部分|部分|款项)?(?:（待核）|\(待核\))?(?:对应)?(?:的)?(?:实际)?"
    r"(?:支付|交付|转账|付款|收款|到账|汇款|银行)?"
    r"(?:凭证|记录|流水|回单|证据|证明|材料|情况|方式|时间|来源|去向)"
)


def gap_request(sentence, match):
    """只判断表达形式。调用方必须另行核对同一要件、两份原文及精确金额。"""
    left = re.sub(r"\s+", "", sentence[: match.start()])
    right = re.sub(r"\s+", "", sentence[match.end() :]).rstrip("。！？!?；;")
    label = (_BEFORE.fullmatch(left) and not right) or (not left and _AFTER.fullmatch(right))
    return bool(label or (_ACTION.fullmatch(left) and _OBJECT.fullmatch(right)))


def gap_status(sentence, match):
    """None 表示不是明确标注的差额。限定语只绑定当前金额，不能借用另一事项的待核。"""
    left = re.sub(r"\s+", "", sentence[: match.start()])
    right = re.sub(r"\s+", "", sentence[match.end() :])
    before, after = _BEFORE.search(left), _AFTER.match(right)
    if not (before or after):
        return None
    prefix = left[: before.start()] if before else left
    suffix = right[after.end() :] if after else right
    prefix = re.split(r"[,，；;]", prefix)[-1]
    parts = re.split(r"[,，；;]", suffix.lstrip("，,"), maxsplit=1)
    suffix = parts[0]
    if len(parts) == 2 and re.fullmatch(r"(?:是否)?已(?:经)?(?:付清|付款|支付|交付|清偿)", suffix):
        suffix = parts[1]
    if _NEGATED.search(prefix) or _NEGATED.search(suffix):
        return "missing"
    subject = re.sub(r"^(?:该|此|上述|该笔)?(?:款项|部分|差额|款|的来源|的去向)?", "", suffix)
    # 括注必须紧邻该差额。移除的仅是用于比对的括号，不改写意见。
    subject = subject.rstrip("。！？!?；;")
    if (subject.startswith("（") and subject.endswith("）")) or (
        subject.startswith("(") and subject.endswith(")")
    ):
        subject = subject[1:-1]
    subject = re.sub(r"^是否(?:已|实际)?(?:交付|支付|付款|收款|清偿)", "", subject)
    pending = _PENDING.match(subject)
    if pending and re.fullmatch(
        r"(?:其来源|其去向|实际交付情况|交付情况|差额来源)?[。！？!?；;\n]*",
        subject[pending.end() :],
    ):
        return "qualified"
    if any(
        prefix[m.end() :] in ("", "的", "该", "这笔", "上述") for m in _PENDING.finditer(prefix)
    ):
        return "qualified"
    if _PENDING.search(suffix) or re.search(r"需补充|有疑问|待补充|有争议|仍有待", suffix):
        return "review"
    return "missing"


_CLAUSE = re.compile(r"(?<!\d)[,，]|[,，](?!\d)|[;；\n]|但是|但|然而|不过|却|而且|且")
_PERFORMED = re.compile(
    r"(?:已(?:经)?|实际)(?:全额|足额|全部|实际)?(?:收到|收款?|付款?|转账?|交付|支付|归还|清偿|履行)"
    r"|(?:已(?:经)?|未|没有)(?:全部|全额|足额)?(?:到账|结清|付清|交付|支付|付款|清偿|履行)"
    r"|(?:已(?:经)?|另行?|实际)?(?:以|用|通过)?现金(?:方式)?(?:交付|支付|付款|结清|清偿)"
    r"|(?:足额|全额)(?:交付|支付|清偿)|收到|付清|未付(?!诸)|(?:尚欠|仍欠)(?!缺)"
)
_LIMIT = re.compile(
    r"(?:(?:难以|无法|不能|不足以|未能|尚不能|没有证据|尚无证据|缺乏证据)"
    r"(?:直接|单独|据此)?(?:认定|证明|确认|推定|说明|判断|确定|表明)"
    r"|是否(?:另有)?|能否(?:认定|证明|确认)?|有无证据证明)"
    r"(?:(?:请求方|被请求方|原告|被告|借款人|出借人)主张的)?"
    r"(?:该笔|该|上述|本案)?(?:借款人|出借人|原告|被告|对方|款项|借款|资金|本金)?"
    r"(?:差额)?(?:人民币)?(?:[\d.,，]+[万亿]?元)?$"
)
_DOUBT = re.compile(r"可能|或许|疑似|或已|如果|若|假设|尚缺|有待|存在争议|存疑|待核|有疑问")
# 仅比较材料记载和实际履行两个概念。整段匹配，不能让比较词遮住另一项履行断言。
_AMOUNT_COMPARISON = re.compile(
    r"(?:借条|借据|合同|回单|转账凭证|书面材料|凭证)?(?:上|中)?"
    r"(?:所载|记载|载明|约定|票面|名义)?(?:的)?(?:金额|数额)"
    r"(?:并)?不(?:能)?(?:直接|当然)?(?:等同于|等于|代表|意味着|推定为)"
    r"(?:借款|款项|本金)?实际(?:交付|支付|收款|付款|转账)(?:的)?(?:金额|数额)"
)
_BURDEN = re.compile(
    r"(?:请求方|被请求方|原告|被告|借款人|出借人)(?:应当|应|须)?(?:就|对)"
    r"(?:该笔|该|本案)?(?:借款|本金|款项|资金)(?:是否)?(?:足额|全额|实际)(?:交付|支付)"
    r"(?:这一事实|一事|问题)?(?:承担|负有|负担)(?:相应的?)?举证责任"
)
_CONDITIONAL_AMOUNT = re.compile(
    r"(?:方可|才可|才能)(?:认定|确认|判断)(?:借款|款项)?实际(?:交付|支付)(?:的)?(?:金额|数额)"
)
_PERFORMANCE_TOPIC = r"(?:借款|款项|本金)?(?:实际|足额|全额|现金)(?:交付|支付|收款|付款|转账)"
_REQUEST = (
    r"(?:请|建议|尚需|仍需|需要?|应当?|须)?(?:进一步)?"
    r"(?:(?:向|由|请|要求)(?:请求方|被请求方|原告|被告|出借人|借款人|双方|当事人))?"
)
_VERIFY = r"(?:核实|核对|查明|核查|查证|核验|回查)"
# 核查对象只允许中性名词短语。须整段匹配，避免用“核实”掩盖后文的履行断言。
_PROOF_REQUEST = re.compile(
    _REQUEST
    + rf"(?:{_VERIFY}|调取|补充|提供|提交|收集|索取)"
    + _PERFORMANCE_TOPIC
    + r"(?:的)?(?:完整|相应|相关|具体|全部|直接|书面)?"
    r"(?:凭证|记录|材料|依据|证据链?|证明材料|情况|金额|时间|方式|事实)"
    r"(?:(?:及|和|与)(?:其|相应的?|相关的?|适用的?)?(?:法律|规则|法条)?(?:适用的?)?(?:依据|规定|要求)"
    r"|(?:以便?|来)?(?:满足|符合|达到|核对)(?:该|本|虚构|所引|模拟)?(?:规则|法律|法条)(?:的)?(?:要求|规定|条件))?"
)
# 金额与原句仍由上层逐项核验。仅识别完整的“核实某笔款项的交付方式”问项。
_TRANSFER_INQUIRY = re.compile(
    _REQUEST + _VERIFY
    + r"(?:该笔|这笔|本案)?(?:人民币)?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d{1,2})?[万亿]?元"
    r"(?:借款|款项|本金)的实际(?:交付|支付|转账)(?:方式|时间|金额)"
    r"(?:(?:与|及|和)(?:其)?对应(?:的)?(?:交易|流水|凭证|记录))?"
)
_VERIFY_TOPIC = re.compile(
    r"(?:" + _REQUEST + r"|(?:L\d{2,3}(?:\.\d+)?)?(?:虚构|模拟|相关|该|所引|本案|本条)?"
    r"(?:规则|法律|法条|规定)(?:明确|规定|载明)?(?:要求|需|应|须|提示)(?:进一步)?)"
    + _VERIFY
    + _PERFORMANCE_TOPIC
)
_RELATION_REQUEST = re.compile(
    _REQUEST + _VERIFY + r"(?:借条|借据|借款合同|合同|回单|转账凭证|转账回单|收据)(?:的|上|中)?"
    r"(?:签署|签订|签发|出具|形成|制作|记载|所载|载明|约定)?"
    r"(?:时间|金额|数额|内容|性质|效力|背景|原因|用途|情况|事实|真实性|原件|本金|款项|行为)?"
    r"(?:及与|并与|与|和|及)"
    + _PERFORMANCE_TOPIC
    + r"(?:时间|金额|数额|方式)?(?:之间)?(?:的)?(?:对应|关联|因果)?关系"
)
_METHOD_REQUEST = re.compile(
    _REQUEST
    + _VERIFY
    + r"(?:是否(?:另有|存在|还有|有)?|有无)(?:另行?)?(?:以|用)?现金(?:交付|支付|付款)"
    r"(?:(?:、|或|及|和)(?:分笔|分期|分次|其他|多笔|银行|另行)?(?:转账|支付|交付|付款)){0,3}"
    r"(?:等(?:其他|其它)?(?:支付|交付|付款|转账)?)?(?:的)?(?:凭证|记录|材料|流水|证据)?"
)
# 只有明确说明材料无法区分款项状态的并列问项才适用，单列“已付”仍按履行断言处理。
_UNRESOLVED_STATES = re.compile(
    r"(?:转账|银行|付款|交易)?(?:回单|凭证|流水|记录|材料|证据)(?:本身|范围|内容|信息|记载|原文|中)?"
    r"(?:(?:未|未能|不能|无法|难以|不足以)(?:区分|说明|明确|标明|确认|判断|体现|反映|显示)"
    r"|(?:尚缺|尚无|缺乏|缺少|缺失|未见|没有)(?:关于|对于|涉及|针对|有关|表明|任何|诸如)?)"
    r"(?:该款|款项)?(?:属于|为|系)?已付(?:款)?(?:、|或|和|与)未付(?:款)?"
    r"(?:(?:或|及|、|和)(?:尚欠|待付|应付|已结清))?(?:的)?"
    r"(?:直接|明确|具体|书面|相关)?(?:款项|金额|数额|部分|状态|情况|说明|记载|记录|证据|表述|信息)"
)
# 并列讨论多种状态、补证请求中夹有规则适用条件时可能存在歧义。只提示复核，不放行。
_STATUS_DISCUSSION = re.compile(
    r"(?:回单|凭证|流水|记录|材料|证据).{0,6}(?:未见|尚缺|缺少|缺乏|不明|不足|欠缺|无法|不能|难以)"
    r".{0,6}已付(?:款)?(?:、|或|和|与)未付(?:款)?(?:或|及|、|和)(?:尚欠|待付|应付)的?.{0,6}"
    r"(?:证据|记载|记录|依据|凭证|信息|说明|表述|证明|材料|结论|判断|事实|认定|金额|约定|内容)"
)
_PROOF_AND_RULE = re.compile(
    _REQUEST
    + r"(?:调取|补充|提供|提交|收集|索取)"
    + _PERFORMANCE_TOPIC
    + r"(?:的)?(?:完整|相应|相关|具体|全部|直接|书面)?(?:凭证|记录|材料|依据|证据链?|证明材料)"
    r".{0,6}(?:适用|认定|符合|满足|核实|规则|法律|要求|依据|证明|举证|支持|判断)"
    r"(?:的|之|该|为|所|于|据|可|与|其|应|本|及|对)?(?:依据|规定|条件|范围|规则|标准|要件|法律|法条|要求)"
)
_OPEN_QUESTION = re.compile(
    _PERFORMANCE_TOPIC + r"(?:(?:的)?(?:情况|事实|金额|时间|方式|数额))?"
    r"(?:尚|仍)?(?:待|需|须|有待)(?:进一步)?(?:证明|核实|核对|查明|核查|确认)"
)
_MISSING_PROOF = re.compile(
    r"(?:尚缺|缺少|没有|缺乏)(?:实际|足额|全额|现金)?(?:交付|支付|收款|付款|转账)"
    r"(?:的)?(?:凭证|记录|材料|依据|证据)"
)
_BURDEN_SUBJECT = re.compile(
    r"(?:关于)?" + _PERFORMANCE_TOPIC + r"(?:的)?举证责任由"
    r"(?:请求方|被请求方|原告|被告|借款人|出借人)承担"
)


def performance_status(sentence, passages):
    """逐分句区分证明不足、表述存疑和无依据的履行断言。"""
    if not _PERFORMED.search(sentence):
        return None
    if any(sentence.strip() == s.strip().rstrip("。！？!?") for s in passages):
        return None
    review = False
    for clause in _CLAUSE.split(sentence):
        clause = clause.strip()
        actions = list(_PERFORMED.finditer(clause))
        if not actions:
            continue
        if any(
            rule.fullmatch(clause)
            for rule in (
                _AMOUNT_COMPARISON,
                _BURDEN,
                _CONDITIONAL_AMOUNT,
                _PROOF_REQUEST,
                _TRANSFER_INQUIRY,
                _VERIFY_TOPIC,
                _RELATION_REQUEST,
                _METHOD_REQUEST,
                _UNRESOLVED_STATES,
                _MISSING_PROOF,
                _OPEN_QUESTION,
                _BURDEN_SUBJECT,
            )
        ):
            continue
        if (len(actions) <= 3 and _STATUS_DISCUSSION.fullmatch(clause)) or (
            len(actions) == 1 and _PROOF_AND_RULE.fullmatch(clause)
        ):
            review = True
            continue
        for action in actions:
            prefix = clause[: action.start()].strip()
            suffix = clause[action.end() :].strip()
            if action[0].startswith("实际") and re.fullmatch(
                r"(?:情况|事实|金额|时间|方式)(?:尚|仍)?(?:未明|不明|存疑|待核实|待查明)",
                suffix,
            ):
                continue
            limit = _LIMIT.search(prefix)
            if limit and not re.search(
                r"(?:并非|不是|不|没有|否认|排除)$", prefix[: limit.start()]
            ):
                continue
            if _DOUBT.search(prefix) or re.search(r"的(?:证据|依据)(?:仍)?不足", suffix):
                review = True
                continue
            return "unsupported"
    return "review" if review else None
