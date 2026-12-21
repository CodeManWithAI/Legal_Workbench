"""Recover transaction rows from aligned cells or page snippets. Preserve all sources."""

from __future__ import annotations

import re
from collections import defaultdict

from protocol import MAX_TEXT, union

HEADERS = {
    "time": ("交易时间", "交易日期", "记账日期", "日期", "时间"),
    "amount": ("金额", "交易金额", "发生额", "转账金额", "收支金额"),
    "currency": ("币种", "货币", "货币种类"),
    "payer": ("付款方", "付款人", "付款户名", "付款人姓名", "汇款人"),
    "payee": ("收款方", "收款人", "收款户名", "收款人姓名", "收款人名称"),
    "account": ("账号", "帐号", "账户", "对方账号", "卡号", "银行账号"),
    "summary": ("摘要", "用途", "交易摘要", "备注", "事由"),
    "balance": ("余额", "账户余额", "交易余额"),
    "direction": ("交易方向", "方向", "借贷标记", "收支类型", "收支"),
}
HEADER = {v: k for k, labels in HEADERS.items() for v in labels}


def column(unit):
    loc = unit["location"]
    return loc["column"] if "column" in loc else loc["x"] + loc["w"] / 2


def normalize(name, value):
    from rules import monetary

    s = value.strip()
    if name in {"amount", "balance"}:
        return monetary(s)
    if name == "currency":
        return {"人民币": "CNY", "人民币元": "CNY", "元": "CNY", "美元": "USD"}.get(
            s, s
        )
    if name == "direction":
        return {
            "收入": "入",
            "收": "入",
            "转入": "入",
            "入账": "入",
            "支出": "出",
            "付": "出",
            "转出": "出",
            "出账": "出",
        }.get(s, s)
    return s


def grouped_rows(units):
    tables = defaultdict(lambda: defaultdict(list))
    pages = defaultdict(list)
    for u in units:
        loc = u["location"]
        if u["kind"] == "CELL":
            table = (loc["type"], loc.get("sheet_index", loc.get("table")))
            tables[table][loc["row"]].append(u)
        if loc["type"] == "page" and u["kind"] != "MESSAGE":
            pages[loc["page"]].append(u)
    for rows in tables.values():
        yield [sorted(row, key=column) for row in rows.values()]
    for page in pages.values():
        rows = []
        center = None
        for u in sorted(
            page, key=lambda a: a["location"]["y"] + a["location"]["h"] / 2
        ):
            loc = u["location"]
            y = loc["y"] + loc["h"] / 2
            if center is None or abs(y - center) > loc["h"] * 0.55:
                rows.append([])
                center = y
            rows[-1].append(u)
        yield [sorted(row, key=column) for row in rows]


def header_name(text):
    return HEADER.get(re.sub(r"\s+|[（(]元[）)]", "", text))


def transactions(out):
    from rules import propose

    seen = set()
    for rows in grouped_rows(list(out.units)):
        header = {}
        for row in rows:
            new = {
                column(u): header_name(u["text"]) for u in row if header_name(u["text"])
            }
            if "amount" in new.values() and len(set(new.values())) >= 3:
                header = new
                for u in row:
                    u["quality"]["statement_header"] = header_name(u["text"])
                continue
            if not header or not row:
                continue
            if re.fullmatch(
                r"(合计|小计|本页合计|总计|期末余额)[:：]?", row[0]["text"].strip()
            ):
                continue
            loc = row[0]["location"].copy()
            fields = {name: None for name in HEADERS}
            is_page = loc["type"] == "page"
            raw = []
            ambiguous = False
            for col in row:
                pos = column(col)
                anchor = min(header, key=lambda x: abs(x - pos))
                if not is_page and pos != anchor:
                    continue
                if is_page and abs(anchor - pos) > 0.12:
                    ambiguous = True
                    continue
                name = header[anchor]
                if fields[name] is not None:
                    ambiguous = True
                    continue
                s = col["text"]
                start = sum(len(t) + 1 for t in raw)
                raw.append(s)
                fields[name] = {
                    "raw": s,
                    "normalized": normalize(name, s),
                    "location": col["location"],
                    "start": start,
                    "end": start + len(s),
                }
            if is_page:
                loc = union([u["location"] for u in row])
            elif loc["type"] == "cell":
                loc["range"] = loc["cell"] + ":" + row[-1]["location"]["cell"]
            if not fields["amount"]:
                out.issue(
                    "STATEMENT_CONTINUATION",
                    "流水存在续行或缺失金额，请对照上一行及相邻页",
                    "SERIOUS",
                    loc,
                )
                continue
            value = "\t".join(raw)
            if len(value) > MAX_TEXT:
                out.issue(
                    "STATEMENT_LONG", "流水行过长，请逐格查阅原件", "SERIOUS", loc
                )
                continue
            missing = [
                k for k, v in fields.items() if v is None or v["normalized"] is None
            ]
            amount = fields["amount"]["normalized"]
            direction = (fields["direction"] or {}).get("normalized")
            conflict = bool(amount and amount.startswith("-") and direction == "入")
            if missing or ambiguous or conflict:
                out.issue(
                    "STATEMENT_REVIEW",
                    "流水字段缺失或可能错位，需对照原行核实金额及方向",
                    "SERIOUS",
                    loc,
                )
            signature = tuple((fields[k] or {}).get("normalized") for k in HEADERS)
            if signature in seen:
                out.issue(
                    "STATEMENT_REPEAT",
                    "存在相同流水行，请核对是否重复记录",
                    "NORMAL",
                    loc,
                )
            seen.add(signature)
            loc.pop("start", None)
            loc.pop("end", None)
            out.emit(
                "TRANSACTION",
                value,
                loc,
                method="RULE",
                fields=fields,
                missing=missing,
                ambiguous=ambiguous,
                conflict=conflict,
            )
            for name, entry in fields.items():
                if entry:
                    propose(
                        out.units[-1],
                        name.upper(),
                        HEADERS[name][0],
                        entry["start"],
                        entry["end"],
                        normalized=entry["normalized"],
                    )
