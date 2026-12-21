"""只记录可观察的技术信号。无可靠参考的维度保持未知。"""

import re
from collections import defaultdict

CRITICAL = {"AMOUNT", "DATE", "ACCOUNT", "IDENTITY", "NEGATION", "PERSON", "RELATIVE_DATE"}
PRIVATE = re.compile(r"(?<![0-9])[0-9]{17}[0-9Xx](?![0-9])|银行卡号|身份证号码|病历编号|未成年人")
PAGE = re.compile(r"第\s*(\d{1,4})\s*页\s*[/，,]?\s*共\s*(\d{1,4})\s*页")


def inspect(output, item):
    pages = defaultdict(list)
    issues = output.setdefault("issues", [])
    for u in output.get("units", []):
        loc = u["location"]
        q = u.setdefault("quality", {})
        q["sensitivity"] = max(
            item.sensitivity, "L3" if PRIVATE.search(u["text"]) else item.sensitivity
        )
        if loc["type"] == "page":
            pages[loc["page"]].append(u)
    for page, rows in pages.items():
        flags = {v["code"] for v in issues if v.get("location", {}).get("page") == page}
        previous = None
        for u in rows:
            q = u["quality"]
            loc = u["location"]

            def report(code, detail, severity, flags=flags, loc=loc):
                if code not in flags:
                    issues.append(
                        {"code": code, "detail": detail, "severity": severity, "location": loc}
                    )
                    flags.add(code)

            focus = any(x.get("kind") in CRITICAL for x in u.get("candidates", []))
            uncertain = q.get("confidence") is not None and q["confidence"] < 0.88
            blur = q.get("sharpness") is not None and q["sharpness"] < 20
            if blur:
                report("BLUR", "图片清晰度偏低，请核对原文", "NORMAL")
            if uncertain:
                report(
                    "LOW_CONFIDENCE", "文字辨认不稳定，请比对原件", "SERIOUS" if focus else "NORMAL"
                )
            second = q.get("alternate_ocr") or q.get("second_reading")
            conflict = second and "".join(second.split()) != "".join(u["text"].split())
            if conflict and focus:
                report(
                    "FIELD_CONFLICT", "金额、日期、主体或否定表述的读数不同，请逐项核验", "SERIOUS"
                )
            if previous and loc["y"] + loc["h"] < previous["y"] and loc["x"] <= previous["x"]:
                report("READ_ORDER", "版面阅读顺序可能不连续，请对照原页", "NORMAL")
            previous = loc
            incomplete = any(k.startswith(("STATEMENT_", "TABLE_", "MISSING_")) for k in flags)
            if "\ufffd" in u["text"] or u["text"].endswith("（下转"):
                incomplete = True
                report("INCOMPLETE", "段落可能不完整，请核对相邻页", "NORMAL")
            q["dimensions"] = {
                "clarity": "CHECK" if blur else "OK" if "sharpness" in q else "UNKNOWN",
                "recognition": "CHECK"
                if uncertain
                else "OK"
                if q.get("confidence") is not None
                else "UNKNOWN",
                "order": "CHECK" if "READ_ORDER" in flags else "OK" if len(rows) > 1 else "UNKNOWN",
                "integrity": "CHECK" if incomplete else "UNKNOWN",
                "consistency": "CHECK"
                if focus and (conflict or uncertain)
                else "OK"
                if second
                else "UNKNOWN",
            }
            if item.ext == "pdf":
                match = PAGE.search(u["text"])
                if match and int(match[1]) != page:
                    report(
                        "PAGE_SEQUENCE",
                        "印刷页码与文件顺序不一致，请核对封面、缺页及附件。",
                        "NORMAL",
                    )


def restrict_attachments(checks, docs):
    if checks.get("attachments"):
        checks = dict(checks)
        refs = checks["attachments"]
        checks["attachments"] = [
            r for r in refs if r in docs and docs[r]["source_check"] == "CHECKED"
        ]
    return checks
