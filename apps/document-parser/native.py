"""Deterministic readers for text, word processor documents and spreadsheets."""

from __future__ import annotations

import datetime
import hashlib
import io
import re
import zipfile
from decimal import Decimal
from pathlib import PurePosixPath

from defusedxml.ElementTree import fromstring, iterparse
from protocol import Rejected


def document(data, ext, result):
    if ext == "txt":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise Rejected("文本并非有效 UTF-8，请核对编码") from exc
        byte_start = 3 if data.startswith(b"\xef\xbb\xbf") else 0
        start = 0
        for line_no, line in enumerate(text.splitlines(keepends=True), 1):
            content = line.rstrip("\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029")
            result.emit(
                "TEXT",
                content,
                {
                    "type": "text",
                    "line": line_no,
                    "start": start,
                    "byte_start": byte_start,
                    "newline": line[len(content) :],
                },
            )
            start += len(line)
            byte_start += len(line.encode())
        return

    converted = ext == "doc"
    original = data
    if converted:
        from legacy import convert

        data, version = convert(data)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = z.infolist()
        if (
            len(files) > 4096
            or sum(f.file_size for f in files) > (128 << 20)
            or len({f.filename.casefold() for f in files}) != len(files)
        ):
            raise Rejected("文档结构超出可处理范围")
        for f in files:
            name = f.filename.lower()
            if (
                name.startswith("/")
                or ".." in PurePosixPath(name).parts
                or "\\" in name
                or f.flag_bits & 1
                or "vbaproject" in name
                or "activex/" in name
                or "embeddings/" in name
            ):
                raise Rejected("请核对文档中的加密内容、宏或嵌入对象")
            if name.endswith(".rels"):
                for rel in fromstring(z.read(f)):
                    if rel.get("TargetMode", "").lower() == "external":
                        result.issue(
                            "EXTERNAL_SKIPPED", "已忽略外部引用，请对照原件核实", "INFO"
                        )
                        break
        if ext == "xlsx":
            workbook(data, z, result)
        else:
            word(data, result)
            if converted:
                from legacy import align_legacy

                align_legacy(original, result)
                digest = hashlib.sha256(data).hexdigest()
                for unit in result.units:
                    unit["quality"].update(
                        method="CONVERTED",
                        converted_sha256=digest,
                        converter=version,
                        mapping=unit["quality"].get("mapping", "converted_structure"),
                    )
                result.issue(
                    "DOC_MAPPING",
                    "旧版文档位置按转换后的段落和表格表示，请对照原件核对",
                    "SERIOUS",
                )


def heading_level(paragraph):
    from docx.oxml.ns import qn

    for root in (paragraph._p, getattr(paragraph.style, "element", None)):
        if root is not None:
            tag = root.find("./" + qn("w:pPr") + "/" + qn("w:outlineLvl"))
            if tag is not None:
                level = int(tag.get(qn("w:val")))
                return level + 1 if 0 <= level <= 8 else 0
    match = re.fullmatch(
        r"(?:Heading|标题)\s*([1-9])",
        getattr(paragraph.style, "name", ""),
        re.IGNORECASE,
    )
    return int(match.group(1)) if match else 0


def word(data, result):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    if doc.inline_shapes or doc.element.xpath(
        "//w:txbxContent|//w:ins|//w:del|//w:drawing"
    ):
        result.issue(
            "WORD_EMBEDDED",
            "文档包含图片、文本框或修订痕迹，相关内容须对照原件补核",
            "SERIOUS",
        )
    path = {}
    pnum = tnum = 0
    for block, item in enumerate(doc.iter_inner_content(), 1):
        if isinstance(item, Paragraph):
            pnum += 1
            level = heading_level(item)
            if level and item.text.strip():
                path = {i: v for i, v in path.items() if i < level}
                path[level] = item.text[:256]
            location = {
                "type": "paragraph",
                "paragraph": pnum,
                "block": block,
                "path": list(path.values()),
                "level": level,
            }
            result.emit("HEADING" if level else "TEXT", item.text, location)
        else:
            tnum += 1
            for rn, row in enumerate(item.rows, 1):
                column = row.grid_cols_before + 1
                # Direct XML iteration preserves source columns and avoids duplicate merged text.
                for tc in row._tr.tc_lst:
                    span = tc.grid_span
                    if tc.vMerge != "continue":
                        entries = [Paragraph(p, item) for p in tc.p_lst]
                        text = "\n".join(p.text for p in entries)
                        loc = {
                            "type": "paragraph",
                            "block": block,
                            "table": tnum,
                            "row": rn,
                            "column": column,
                            "span": span,
                            "path": list(path.values()),
                        }
                        if tc.find(qn("w:tbl")) is not None:
                            result.issue(
                                "NESTED_TABLE", "嵌套表格待补核", "SERIOUS", loc
                            )
                        result.emit("CELL", text, loc)
                    column += span


def sheet_metadata(z, sheet):
    """Read worksheet facts omitted by openpyxl's streaming reader. No extraction."""
    from openpyxl.worksheet.cell_range import CellRange

    values = {}
    merges = {}
    hidden_rows = set()
    hidden_columns = []
    with z.open(sheet._worksheet_path) as stream:
        for _, node in iterparse(stream, events=("end",)):
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "mergeCell":
                rng = CellRange(node.attrib["ref"])
                merges[(rng.min_row, rng.min_col)] = rng.coord
            elif tag == "row":
                if node.get("hidden") in ("true", "1"):
                    hidden_rows.add(int(node.attrib["r"]))
            elif tag == "col" and node.get("hidden") in ("true", "1"):
                hidden_columns.append(
                    (int(node.attrib["min"]), int(node.attrib["max"]))
                )
            elif tag == "c":
                v = node.find("{*}v")
                f = node.find("{*}f")
                values[node.get("r")] = (
                    v.text if v is not None else None,
                    f.text if f is not None else None,
                    f is not None,
                    node.get("t", "n"),
                )
                if len(values) > 100000:
                    raise Rejected("工作表单元格超限，请拆分材料")
            elif tag in {"f", "v"}:
                continue
            node.clear()
    return values, merges, hidden_rows, hidden_columns


def display_value(value, number_format, raw):
    """Forms we can render faithfully. Never recalculate a cell."""
    if isinstance(value, (datetime.date, datetime.time)):
        stamp = value.isoformat()
        if (
            isinstance(value, datetime.datetime)
            and value.time() == datetime.time()
            and not re.search(r"[hs]", number_format, re.IGNORECASE)
        ):
            stamp = value.date().isoformat()
        return stamp, stamp
    if type(value) in (int, float) and raw is not None:
        num = Decimal(raw)
        if not num.is_finite() or abs(num.adjusted()) > 400:
            raise Rejected("数值超出支持范围，请核对原表")
        normalized = format(num, "f")
        fmt = number_format.split(";")[0]
        if re.fullmatch("0{2,64}", fmt) and num == int(num):
            return normalized.zfill(len(fmt)), normalized
        match = re.fullmatch(r'["\\]?([￥¥$€£]?)"?\s*(#,##)?0(?:\.(0{1,24}))?(%?)', fmt)
        if match:
            symbol, comma, zero, percent = match.groups()
            shown = num * 100 if percent else num
            return symbol + format(
                shown, ("," if comma else "") + "." + str(len(zero or "")) + "f"
            ) + percent, normalized
        return normalized, normalized
    return str(value), str(value)


def workbook(data, z, result):
    from openpyxl import load_workbook

    book = load_workbook(
        io.BytesIO(data), read_only=True, data_only=True, keep_links=False
    )
    try:
        for idx, sheet in enumerate(book.worksheets, 1):
            values, merges, hidden_rows, hidden_columns = sheet_metadata(z, sheet)
            if not values:
                result.issue(
                    "EMPTY_SHEET",
                    "空白工作表",
                    "INFO",
                    {"type": "cell", "sheet": sheet.title, "sheet_index": idx},
                )
                continue
            # Ignore inflated or stale <dimension> values.
            sheet.reset_dimensions()
            for row in sheet.iter_rows():
                for cell in row:
                    if not hasattr(cell, "coordinate"):
                        continue
                    raw, formula, has_formula, data_type = values.get(
                        cell.coordinate, (None, None, False, None)
                    )
                    merged = merges.get((cell.row, cell.column))
                    loc = {
                        "type": "cell",
                        "sheet": sheet.title,
                        "sheet_index": idx,
                        "cell": cell.coordinate,
                        "range": merged or cell.coordinate,
                        "row": cell.row,
                        "column": cell.column,
                    }
                    if has_formula and cell.value is None:
                        result.issue(
                            "FORMULA_UNCACHED",
                            "公式无缓存值，请对照工作簿核实",
                            "SERIOUS",
                            loc,
                        )
                        continue
                    if cell.value is None:
                        continue
                    hidden = (
                        sheet.sheet_state != "visible"
                        or cell.row in hidden_rows
                        or any(a <= cell.column <= b for a, b in hidden_columns)
                    )
                    display, normalized = display_value(
                        cell.value, cell.number_format, raw
                    )
                    if cell.data_type == "e":
                        result.issue(
                            "CELL_ERROR", "单元格含错误值，请人工核对", "SERIOUS", loc
                        )
                    result.emit(
                        "CELL",
                        display,
                        loc,
                        hidden=hidden,
                        merged=bool(merged),
                        number_format=cell.number_format,
                        raw=raw if data_type in ("n", "d") else None,
                        normalized=normalized[:8000],
                        formula_cache=has_formula,
                        formula=("=" + formula[:2048] if formula else None),
                        epoch=book.epoch.date().isoformat(),
                    )
    finally:
        book.close()
