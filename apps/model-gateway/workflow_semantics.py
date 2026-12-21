"""独立语义任务的网关入口。仅允许按最终请求核验过的脱敏纯文本。"""

import json
import os
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway import semantic
from gateway.policy import Refused


# 与另一端共用词表，仅允许可完整分词的中文交易语句。词表外内容保留本地。
def _tokens():
    try:
        words = set(
            Path(__file__).with_name("workflow_terms.txt").read_text(encoding="utf8").split()
        )
    except (OSError, UnicodeError):
        return None
    if not words or not all(re.fullmatch(r"[\u3400-\u9fff]+", w) for w in words):
        return None
    return re.compile(
        r"〔主体[1-9][0-9]{0,5}〕|[0-9]{1,6}(?:[,，][0-9]{3})*(?:\.[0-9]+)?(?=[ \t]*[元圆块万亿年月日号周天点分])"
        r"|[ \r\n\t　，。！？：；、“”‘’（）,.!?;:()￥¥+-]|"
        + "|".join(sorted(words, key=lambda w: (-len(w), w)))
        + r"|[零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟萬億]"
    )


TOKEN = _tokens()


def _allowed(raw):
    if TOKEN is None:
        return False
    cursor = 0
    while cursor < len(raw):
        token = TOKEN.match(raw, cursor)
        if not token:
            return False
        cursor = token.end()
    return True


def check(packet):
    if not isinstance(packet, dict) or set(packet) != {
        "mode",
        "lines",
        "levels",
        "authorized",
        "reserved",
        "prompt",
    }:
        raise Refused("BAD_SCOPE")
    lines = packet["lines"]
    if (
        packet["authorized"] is not True
        or not isinstance(lines, list)
        or not lines
        or packet["levels"] != ["L1"] * (len(lines) + 1)
        or packet["prompt"] != semantic.PROMPT_VERSION
    ):
        raise Refused("BAD_SCOPE")
    body = semantic.prepare(lines)
    if any(len(line) > 800 or not _allowed(line) for line in lines):
        raise Refused("PRIVATE")
    joined = "".join(lines)
    # 按整个出站请求检查被分隔符、换行或分段打断的号码。
    if re.search(r"(?:[\d零〇一二三四五六七八九幺][\W_]*){7}", joined):
        raise Refused("PRIVATE")
    return semantic.upper(body)


def execute(packet):
    ceiling = check(packet)
    if packet["mode"] == "estimate":
        semantic.tariff(semantic.datetime.now(semantic.CST))
        return {"upper": str(ceiling), "prompt": semantic.PROMPT_VERSION, "model": semantic.FLASH}
    if packet["mode"] != "analyze" or os.environ.get("CASEAXIS_EVIDENCE_CLOUD") != "hybrid-l1":
        raise Refused("LOCAL_ONLY")
    try:
        value = packet["reserved"]
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,10})?", value):
            raise Refused("BUDGET")
        reserved = Decimal(value)
    except InvalidOperation:
        raise Refused("BUDGET") from None
    if not reserved.is_finite() or reserved != ceiling:
        raise Refused("BUDGET")
    return semantic.analyze(packet["lines"], ceiling)


if __name__ == "__main__":
    try:
        data = json.loads(sys.stdin.buffer.read(131072))
        print(json.dumps(execute(data), allow_nan=False))
    except Refused as error:
        # 不返回输入、地址、厂商报错或鉴权信息。
        print(json.dumps({"refused": str(error)}))
    except Exception:  # noqa: BLE001  子进程错误不向外暴露正文或配置
        sys.exit(1)
