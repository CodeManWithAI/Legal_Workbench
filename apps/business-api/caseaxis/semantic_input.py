"""仅选取当前获准原文。已知身份转为临时编号，材料元数据留在本地。

交易词表是保守的范围筛选，不能识别与常用词重名的身份，也不能证明匿名性。
不替代案件核权、原始敏感度或最小化审查。缺词表、未覆盖表达、改文均留在本地。
"""

import json
import os
import re
import subprocess
import unicodedata
from threading import Timer

from .operations import digest
from .parse_quality import PRIVATE
from .runtime import ROOT

GATEWAY = ROOT / "apps" / "model-gateway"
EXE = GATEWAY / ".venv" / "Scripts" / "python.exe"
# 先判定不可发送的类别，再替换获准片段中已识别身份。脱敏不得改变敏感等级。
FORBID = re.compile(
    r"@|[\\/]|://|www\.|file:|身份证|证件|车牌|护照|户籍|住址|地址|居住|住在|定位|坐标|"
    r"省|市|区|县|街|巷|路|弄|村|镇|小区|楼|栋|室|单元|号院|隐私|手机|联系方式|电话|"
    r"邮箱|病历|诊断|未成年|密码|帐号|账号|银行卡|卡号|微信|二维码|流水号|交易编号|"
    r"[A-Za-z0-9_-]{16,}|〔主体",
    re.IGNORECASE,
)
NUMBER = re.compile(r"(?:[\d零〇一二三四五六七八九幺][\W_]*){7}")
ENTITY = re.compile(
    r"(?:^|[，,。:：\s])([\u3400-\u9fff]{2,32}(?:有限公司|有限责任公司|事务所|合作社|分行|支行))"
    r"|([\u3400-\u9fff]某[甲乙丙丁某]?)"
)
PERSON = re.compile(
    r"(?:借款人|发言人|收款人|付款人|担保人|联系人|债权人|债务人|申请人|发件人|发送人|"
    r"出借人|收件人|原告|被告|甲方|乙方|姓名)[：:\s]+([\u3400-\u9fff·]{2,4})(?=[，、。：:；\s]|$)"
)
# 解析器有时会把“甲方尚未支付货款”中的谓语整体标为姓名，不能抹掉否定和行为。
VERB = re.compile(r"没|未|不|已|尚欠|还款|付|转|收|承诺|归还|愿意|保证|借款|给|欠|告诉|表示|说")


def gateway(command, body, timeout, *, allow_hybrid=False, progress=None):
    if command not in ("workflow_context.py", "workflow_semantics.py", "mining_context.py"):
        raise ValueError("BAD_SCOPE")
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "WINDIR",
            "SYSTEMDRIVE",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "PATH",
            "LOCALAPPDATA",
            "PROGRAMFILES",
        }
    }
    if (
        allow_hybrid is True
        and command == "workflow_semantics.py"
        and isinstance(body, dict)
        and body.get("mode") == "analyze"
        and body.get("authorized") is True
        and isinstance(body.get("lines"), list)
        and 1 <= len(body["lines"]) <= 10
        and body.get("levels") == ["L1"] * (len(body["lines"]) + 1)
        and all(
            isinstance(t, str) and t.strip() and len(t) <= 800 and _allowed(t)
            for t in body["lines"]
        )
        and not NUMBER.search("".join(body["lines"]))
        and os.environ.get("CASEAXIS_EVIDENCE_CLOUD") == "hybrid-l1"
    ):
        env["CASEAXIS_EVIDENCE_CLOUD"] = "hybrid-l1"
    if command == "mining_context.py" and progress is not None:
        return _with_progress(env, body, timeout, progress)
    out = subprocess.run(
        [str(EXE), "-I", str(GATEWAY / command)],
        input=json.dumps(body, ensure_ascii=False).encode(),
        capture_output=True,
        check=False,
        env=env,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if out.returncode or len(out.stdout) > 1_000_000:
        raise ValueError("GATEWAY_UNAVAILABLE")
    result = json.loads(out.stdout)
    if not isinstance(result, dict):
        raise TypeError("GATEWAY_UNAVAILABLE")
    return result


def _with_progress(env, body, timeout, progress):
    """仅接收已完成的编码条数和末行结果，子进程不输出原文。"""
    with subprocess.Popen(
        [str(EXE), "-I", str(GATEWAY / "mining_context.py")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        timer = Timer(timeout, proc.kill)
        timer.start()
        try:
            proc.stdin.write(json.dumps({**body, "progress": True}, ensure_ascii=False).encode())
            proc.stdin.close()
            previous, reply = 0, None
            while line := proc.stdout.readline(1_000_001):
                if len(line) > 1_000_000 or reply is not None:
                    raise ValueError("INVALID_RESPONSE")
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise TypeError("INVALID_RESPONSE")
                if "done" not in value:
                    reply = value
                    continue
                done = value["done"]
                if type(done) is not int or not previous < done <= len(body["texts"]):
                    raise ValueError("INVALID_PROGRESS")
                progress(done)
                previous = done
            if proc.wait() or not reply or previous != len(body["texts"]):
                raise ValueError("INCOMPLETE")
            return reply
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def mining_related(texts, groups, progress=None):
    """仅供本地挖掘与核查。材料用本次运行内的序号代替，拒绝不完整的模型回执。"""
    try:
        options = {"progress": progress} if progress is not None else {}
        reply = gateway("mining_context.py", {"texts": texts, "groups": groups}, 180, **options)
        version = reply["version"]
        if (
            not isinstance(version, str)
            or not version.startswith("bge-m3/")
            or reply["count"] != len(texts)
            or not isinstance(reply["links"], list)
        ):
            return {}, None
        links = {}
        for i, j in reply["links"]:
            if (
                type(i) is not int or type(j) is not int
                or not 0 <= i < len(texts) or not 0 <= j < len(texts)
                or groups[i] == groups[j] or i in links
            ):
                return {}, None
            links[i] = j
        return links, version
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired):
        return {}, None


def related(texts, *, anchors=0):
    if not 2 <= len(texts) <= 128:
        return {}, None
    try:
        payload = {"texts":texts, "anchors":anchors} if anchors else texts
        reply = gateway("workflow_context.py", payload, 180)
        if not isinstance(reply["version"], str) or not reply["version"].startswith("bge-m3/"):
            return {}, None
        links = {
            i: j
            for i, j in reply["links"]
            if type(i) is int
            and type(j) is int
            and i != j
            and 0 <= i < len(texts)
            and 0 <= j < len(texts)
        }
        return links, reply["version"]
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired):
        return {}, None


# 与另一端共用词表，仅允许可完整分词的中文交易语句。词表外内容保留本地。
def _tokens():
    try:
        words = set((GATEWAY / "workflow_terms.txt").read_text(encoding="utf8").split())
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


def _remember(identities, token):
    if (
        isinstance(token, str)
        and 2 <= len(token.strip()) <= 100
        and not token.strip().isnumeric()
        and not VERB.search(token)
    ):
        identities.setdefault(token.strip(), len(identities) + 1)


def _learn(raw, identities):
    for expr in (ENTITY, PERSON):
        for match in expr.finditer(raw):
            _remember(identities, match[match.lastindex])


def mask(raw, identities):
    if not isinstance(raw, str) or len(raw) > 800:
        return None
    compact = "".join(unicodedata.normalize("NFKC", raw).split())
    if (
        not compact
        or FORBID.search(compact)
        or NUMBER.search(compact)
        or PRIVATE.search(compact)
        or any(unicodedata.category(c).startswith("C") and c not in "\n\r\t" for c in raw)
    ):
        return None
    _learn(raw, identities)
    names = sorted((name for name in identities if name and name in raw), key=len, reverse=True)
    if names:
        raw = re.sub("|".join(map(re.escape, names)), lambda m: f"〔主体{identities[m[0]]}〕", raw)
    return raw if len(raw) <= 800 and _allowed(raw) else None


def _current(p, u):
    if (
        p.get("blocked")
        or p["status"] != u["review"]["status"]
        or u["quality"].get("hidden")
        or p.get("eligible") is False
        and p["status"] == "ACCEPT"
        or u["quality"].get("sensitivity") != "L1"
        or any(c.get("kind") in {"ACCOUNT", "IDENTITY", "REFERENCE"} for c in u["candidates"])
    ):
        return False
    if p["status"] == "OPEN":
        return not p.get("accepted_id")
    if p["status"] != "ACCEPT" or not p.get("accepted_id"):
        return False
    # 旧敏感度和候选只对应原始片段。人工改字后不能沿用这份分级。
    accepted = next((h for h in reversed(u["review"]["history"]) if h["action"] == "ACCEPT"), None)
    return bool(
        accepted
        and accepted.get("unit_id") == p["accepted_id"]
        and accepted.get("text") in ("", u["text"])
    )


def collect(view):
    """先收集同一获准范围的身份，再处理原句，避免前文泄露后文才识别的姓名。"""
    rows = {u["id"]: u for u in view["units"]}
    identities = {}
    kept = []
    for order, g in enumerate(view["passages"]):
        parts = g["parts"]
        if not parts or not all(_current(p, rows[p["id"]]) for p in parts):
            continue
        units = [rows[p["id"]] for p in parts]
        raw = "".join(u["text"] for u in units)
        if len(raw) > 800:
            continue
        for u in units:
            _remember(identities, u["quality"].get("sender"))
            _remember(identities, u["location"].get("speaker"))
            for c in u["candidates"]:
                if c.get("kind") in ("PERSON", "ORG"):
                    _remember(identities, c.get("value"))
        _learn(raw, identities)
        kept.append((order, parts, raw))
    result = []
    for order, parts, raw in kept:
        safe = mask(raw, identities)
        if safe:
            result.append(
                {
                    "text": safe,
                    "ids": [p["id"] for p in parts],
                    "versions": [p.get("accepted_id") or p["id"] for p in parts],
                    "order": order,
                }
            )
    return result


def plan(segments, links):
    """按连续原文和邻近指代构造请求。重复段落不重复收取主任务费用。"""
    groups = []
    group = []
    size = 0
    ranges = []
    block = 0
    for i, s in enumerate(segments):
        if i and s.get("order", i) != segments[i - 1].get("order", i - 1) + 1:
            block += 1
        ranges.append(block)
        length = len(s["text"].encode())
        if group and (ranges[i - 1] != block or len(group) >= 5 or size + length > 3600):
            groups.append(group)
            group = []
            size = 0
        group.append(i)
        size += length
    if group:
        groups.append(group)
    for g in groups:
        indexes = list(g)
        size = sum(len(segments[i]["text"].encode()) for i in g)
        for j in [g[0] - 1, g[-1] + 1, *(links.get(i) for i in g)]:
            if (
                type(j) is not int
                or not 0 <= j < len(segments)
                or j in indexes
                or ranges[g[0]] != ranges[j]
                or len(indexes) >= 8
            ):
                continue
            length = len(segments[j]["text"].encode())
            if size + length <= 3600:
                size += length
                indexes.append(j)
        indexes.sort()
        subset = [segments[i] for i in indexes]
        lines = [s["text"] for s in subset]
        positions = {n + 1: segments[i]["ids"] for n, i in enumerate(indexes) if i in g}
        yield {
            "lines": lines,
            "positions": positions,
            "neighbors": {
                segments[i]["ids"][0]: segments[links[i]]["ids"]
                for i in g
                if type(links.get(i)) is int and links[i] in indexes and links[i] != i
            },
            "digest": digest([positions, [(s["versions"], s["text"]) for s in subset]]),
        }
