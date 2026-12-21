"""按同一运行的原文顺序构造临时阅读视图。写入前从原件重新计算。"""

import re
from bisect import bisect_right
from itertools import accumulate

from .continuity import link
from .parse_quality import CRITICAL

END = re.compile(r"""[。！？!?；;…\.][”’」』）)]*\s*$""")
HEADER = re.compile(
    r"^(?:第[零一二三四五六七八九十百千万\d]+[章节条款项]|[（(]?[一二三四五六七八九十\d]+[)）、.．]|附件[一二三\d]*[：:]|[^\s]{1,8}[：:])"
)
# 提取候选只覆盖单段。连读时还要识别断在数字、否定词或相对日期中间的情形。
SENSITIVE = re.compile(
    r"\d{4}[年./-]\d{1,2}[月./-]\d{1,2}日?"
    r"|[\d零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟]{1,30}(?:[.，,]\d{1,10})?(?:万|亿|元|块|圆|年|月|日|号|时|点|天|周)"
    r"|人民币|￥|¥|\d{6,}|[上下]个?[月周]|明[早天年]|昨[天晚]|[前后今]天|去年|账号|身份证"
    r"|尚未|并未|从未|无需|不(?:承认|认可|同意|[是会曾再能应予必欠给收还付转])"
    r"|[没未]支付|没[有收还付转给说借欠]|否认|未[能曾付收还转给]|并非|转述|听说|(?<!证)据说|他说|她说|如果|除非|只有|只要|前提"
    r"|(?:[借收付]款人|甲方|乙方|当事人|姓名|指定账户|身份证号)[：:]"
)


def boundary(a, b, interruptions=(), context=""):
    """hard 禁止连接，soft 允许人工校正，join 默认续读。"""
    x, y = a["location"], b["location"]
    typ = x["type"]
    if (
        typ != y["type"]
        or a["kind"] != b["kind"]
        or any(a.get(k) != b.get(k) for k in ("item_id", "file_version_id", "run_id"))
    ):
        return "hard"
    if any(c.get("kind") == "SPLIT" for c in b.get("candidates", [])):
        return "hard"
    suggestion = link(context or a["text"], b["text"])
    if a["kind"] == "TRANSCRIPT" and typ in ("audio", "video"):
        # ASR 位置有时只保留区间或质量问题，缺少可靠边界时宁可另段。
        if any(type(z.get(k)) is not int for z in (x, y) for k in ("start_ms", "end_ms")):
            return "hard"
        if (
            not x.get("speaker")
            or x.get("speaker") != y.get("speaker")
            or x.get("track") != y.get("track")
            or any(u["quality"].get("overlap") or u["location"].get("overlap") for u in (a, b))
            or not 0 <= y["start_ms"] - x["end_ms"] <= 2500
        ):
            return "hard"
        # 转写失败的片段本身没有原文单元，不能把它当作正常停顿跳过去。
        gap = {**x, "start_ms": x["end_ms"], "end_ms": y["start_ms"]}
        if any(coincides(gap, target) for target in interruptions):
            return "hard"
        if y["start_ms"] - x["end_ms"] > 1200 and suggestion != "join":
            return "soft"
    elif a["kind"] in ("TEXT", "OCR"):
        date_continuation = re.search(r"\d{4}[./-]\s*$", a["text"]) and re.match(
            r"\s*\d{1,2}\.\d{1,2}(?!\d)", b["text"]
        )
        if HEADER.match(b["text"].lstrip()) and not date_continuation:
            return "hard"
        if typ == "page":
            # 扫描表格仍以 OCR 框定位，行列来自结构识别结果。
            left, right = (u["quality"].get("cell") for u in (a, b))
            if (left or right) and (
                left != right
                or not isinstance(left, dict)
                or not {"table", "row", "column"} <= left.keys()
                or x["page"] != y["page"]
            ):
                return "hard"
            if any(u["quality"].get("statement_header") for u in (a, b)):
                return "hard"
            if y["page"] != x["page"]:
                return (
                    "soft"
                    if y["page"] == x["page"] + 1 and x["y"] + x["h"] > 0.78 and y["y"] < 0.22
                    else "hard"
                )
            height = max(x["h"], y["h"])
            if (
                not height * 0.45 <= y["y"] - x["y"] <= height * 2.25
                or abs(y["x"] - x["x"]) > max(0.035, height * 2)
                or y["x"] - x["x"] > height * 1.2
                or min(x["h"], y["h"]) < height * 0.57
                or any(u["quality"].get("direction", [1, 0]) != [1, 0] for u in (a, b))
            ):
                return "hard"
        elif typ == "text":
            if y["line"] != x["line"] + 1 or b["text"].startswith(("　", "  ")):
                return "hard"
        elif typ == "paragraph":
            if (
                x.get("table") is not None
                or y.get("table") is not None
                or x.get("path") != y.get("path")
                or y.get("paragraph", 0) != x.get("paragraph", 0) + 1
            ):
                return "hard"
            return suggestion or "soft"
        else:
            return "hard"
    else:
        return "hard"
    if HEADER.match(a["text"].strip()):
        return "soft"
    return suggestion or ("soft" if END.search(a["text"]) else "join")


def _rect(loc):
    if all(type(loc.get(k)) in (int, float) for k in ("x", "y", "w", "h")):
        x, y, w, h = (loc[k] for k in ("x", "y", "w", "h"))
        if 0 <= x < x + w <= 1.000001 and 0 <= y < y + h <= 1.000001:
            return x, y, x + w, y + h


def coincides(loc, target, code=None):
    if not target:
        return True
    if target.get("type") and loc.get("type") != target.get("type"):
        return False
    if "start_ms" in loc:
        if "track" in target and "track" in loc and loc["track"] != target["track"]:
            return False
        return loc["start_ms"] < target.get("end_ms", float("inf")) and loc["end_ms"] > target.get(
            "start_ms", -1
        )
    if loc.get("type") == "page":
        # PDF 分页任务超时可能只有原任务号。无法确定页或范围时保守覆盖。
        page = target.get("page")
        if page is None and re.fullmatch(r"[1-9]\d{0,2}", str(target.get("part", ""))):
            page = int(target["part"])
        if page is not None and page != loc["page"]:
            return False
        # 阅读顺序、页码及完整性问题可能以首个异常框报出，须保留整页提示。
        if code in {"READ_ORDER", "PAGE_SEQUENCE", "INCOMPLETE", "EMPTY_PAGE"}:
            return True
        a, b = _rect(loc), _rect(target)
        if a and b:
            return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
        return True
    return all(
        loc.get(k) == target[k]
        for k in ("page", "line", "cell", "paragraph", "sheet", "message_id")
        if k in target and k in loc
    )


def warnings(unit):
    q = unit["quality"]
    method = q.get("method")
    if method == "OCR":
        if (q.get("confidence") or 0) < 0.88 or (
            q.get("sharpness") is not None and q["sharpness"] < 20
        ):
            yield "识别不清"
    elif method == "ASR":
        if (
            not unit["location"].get("speaker")
            or q.get("overlap")
            or q.get("language") not in ("zh", "en")
            or q.get("precision") != "utterance"
        ):
            yield "发言归属或音质待核"
    elif method not in ("NATIVE", "RULE", "EXCHANGE", "CONVERTED"):
        yield "质量依据不足"
    if (
        "CHECK" in q.get("dimensions", {}).values()
        or q.get("hidden")
        or q.get("handwriting")
        or "\ufffd" in unit["text"]
    ):
        yield "原件质量待核"
    other = q.get("alternate_ocr") or q.get("second_reading")
    if other and "".join(other.split()) != "".join(unit["text"].split()):
        yield "识别结果不一致"
    if any(c.get("kind") in CRITICAL | {"ORG"} for c in unit.get("candidates", [])):
        yield "关键字段"


def _mark_fields(groups):
    """在可连读范围内匹配一次。只标记实际命中的段落，不改动原字和坐标。"""
    texts = ["".join(g["text"].split()) for g in groups]
    ends = list(accumulate(map(len, texts)))
    for match in SENSITIVE.finditer("".join(texts)):
        first = bisect_right(ends, match.start())
        last = bisect_right(ends, match.end() - 1)
        for i in range(first, last + 1):
            groups[i]["risks"].append("关键金额、时间或陈述")


def passages(units, issues):
    groups = []
    prev = None
    pending = [
        issue
        for issue in issues
        if issue["review"]["status"] not in ("ACCEPT", "REJECT") and issue["severity"] != "INFO"
    ]
    interruptions = [
        issue.get("location")
        for issue in pending
        if issue["severity"] in ("BLOCK", "SERIOUS")
        or issue.get("code") in {"GAP", "UNCOVERED", "ASR_EMPTY", "OVERLAP", "DECODE_FAILED"}
    ]
    for u in units:
        join = boundary(prev, u, interruptions, groups[-1]["text"]) if prev else "hard"
        if join != "join":
            groups.append({"parts": [], "boundary": join, "text": "", "risks": []})
        g = groups[-1]
        start = len(g["text"])
        g["text"] += u["text"]
        part = {"id": u["id"], "start": start, "end": len(g["text"])}
        g["parts"].append(part)
        rev = u["review"]
        reasons = list(warnings(u))
        for issue in pending:
            if coincides(u["location"], issue.get("location"), issue.get("code")):
                reasons.append(issue.get("detail") or "关联问题待核")
                if issue["severity"] in ("BLOCK", "SERIOUS"):
                    part["blocked"] = True
        g["risks"].extend(reasons)
        part["status"] = rev["status"]
        if rev.get("claimed_by") and not rev["mine"]:
            part["blocked"] = True
        if rev["status"] == "ACCEPT":
            part["accepted_id"] = next(
                (h["unit_id"] for h in reversed(rev["history"]) if h["action"] == "ACCEPT"), None
            )
        prev = u
    start = 0
    for i in range(1, len(groups) + 1):
        if i == len(groups) or groups[i]["boundary"] == "hard":
            _mark_fields(groups[start:i])
            start = i
    for g in groups:
        g["risks"] = list(dict.fromkeys(g["risks"]))
        for p in g["parts"]:
            p["eligible"] = not p.get("blocked") and (
                bool(p.get("accepted_id")) or p["status"] == "OPEN" and not g["risks"]
            )
    return groups
