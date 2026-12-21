"""本地中文阅读边界。仅对结构检查允许的相邻原文提供建议。"""

import re

TOPIC = re.compile(
    r"^(?:另外一|另一|第[二三四五六七八九十\d]+|下一)(?:笔|项|件|个问题|份合同|场交易)"
    r"|^(?:再说|下面谈|接下来谈|换个话题|至于|另就|关于另一)"
)
CONDITION = re.compile(r"(?:如果|只有|除非|只要|待|若(?!干)|等到)[^。！？；]*$")
RESULT = re.compile(
    r"^(?:我方|你方|甲方|乙方|我们|我|他|就|则)?(?:才|就|将|方可|可以|应当|再|否则)"
)
INCOMPLETE = re.compile(
    r"(?:未|没|不|没有|不会|未曾|不能|不得|否认|承诺|表示|转述|据说|听说|[他她]说|告诉我|人民币|合计为|金额为)$"
)
ACTION = re.compile(
    r"^(?:我方|你方|甲方|乙方|我们|我|他|她)?"
    r"(?:已|曾|向|再|在|于|将|会|下周|明天|收到|归还|承认|支付|付款|同意|交付|履行|还款|转账|签收|欠|借)"
)
SPLIT = (
    ("支", "付"),
    ("转", "账"),
    ("尚", "未"),
    ("并", "未"),
    ("没", "有"),
    ("归", "还"),
    ("承", "诺"),
    ("收", "到"),
    ("人民", "币"),
    ("不", "承认"),
)
NUMBER = re.compile(r"[\d零一二三四五六七八九十百千万亿]+[.．]?$")
UNIT = re.compile(r"^(?:\d+[年月日万元]|[十百千万亿]*[元圆块]|万元|亿元|年|月|日)")


def link(left, right):
    """返回续句、转题或证据不足。保留原字，仅用去空白副本判断。"""
    a = "".join(left[-160:].split()).rstrip("，,：:。")
    b = "".join(right[:80].split()).lstrip("，,")
    if not a or not b:
        return None
    if TOPIC.match(b):
        return "soft"
    if (
        (CONDITION.search(a) and RESULT.match(b))
        or a.endswith(("如果", "除非", "只有", "只要"))
        or (INCOMPLETE.search(a) and (ACTION.match(b) or b[0].isdigit()))
        or (NUMBER.search(a) and UNIT.match(b))
        or any(a.endswith(x) and b.startswith(y) for x, y in SPLIT)
    ):
        return "join"
    return None
