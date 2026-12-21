from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import openpyxl
import pymupdf as fitz
import pytest
from docx import Document

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parent / "business-api" / "caseaxis"))
from parsing_relations import compare_units
from protocol import Rejected
from run import parse


def call(ext, data, **kwargs):
    args = dict(ext=ext, data=base64.b64encode(data).decode("ascii"), **kwargs)
    proc = subprocess.run(
        [sys.executable, "-I", str(HERE / "run.py")],
        input=json.dumps(args).encode(),
        capture_output=True,
        timeout=90,
        check=True,
    )
    assert not proc.stderr
    return json.loads(proc.stdout.decode("utf-8"))


def saved(doc):
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_text_offsets():
    raw = "\ufeff甲a📑\r\n\n中文\r最后一行\u2028下一段"
    data = raw.encode()
    text = raw.lstrip("\ufeff")
    units = parse("txt", data)["units"]
    assert [u["location"]["line"] for u in units] == [1, 3, 4, 5]
    for u in units:
        loc = u["location"]
        assert u["text"] == text[loc["start"] : loc["end"]]
        assert u["text"] == data[loc["byte_start"] : loc["byte_end"]].decode()
    assert units[0]["location"]["newline"] == "\r\n"
    assert units[1]["location"]["start"] == 6
    units = parse("txt", ("字" * 8033).encode())["units"]
    assert [len(u["text"]) for u in units] == [8000, 33]
    assert units[-1]["location"]["byte_start"] == 24000
    with pytest.raises(Rejected):
        parse("txt", b"\xff\xff")


def test_pdf_rotation_blank():
    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((30, 50), "借款金额 200000 元", fontname="china-s", fontsize=16)
    page.insert_text((30, 130), "Second", fontsize=15)
    page.set_rotation(90)
    doc.new_page()
    raw = doc.tobytes()
    assert parse("pdf", raw) == {"parts": ["1", "2"], "units": [], "issues": []}
    res = parse("pdf", raw, part="1")
    assert len(res["units"]) == 2
    unit = res["units"][0]
    assert "借款" in unit["text"] and "200000" in unit["text"].replace(" ", "")
    loc = unit["location"]
    assert loc["rotation"] == 90 and loc["page"] == 1
    assert 0.76 < loc["x"] < 0.86 and 0.07 <= loc["y"] < 0.09
    assert res["units"][1]["text"] == "Second"
    assert parse("pdf", raw, part="2")["issues"][0]["code"] == "EMPTY_PAGE"
    with pytest.raises(Rejected):
        parse("pdf", raw, part="0")


def test_word():
    doc = Document()
    doc.add_heading("合同", level=1)
    doc.add_paragraph("借款人：王某")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "付款安排"
    table.cell(1, 0).text = "履行期限"
    table.cell(1, 1).text = "2025年5月10日"
    doc.add_heading("还款", level=2)
    doc.add_paragraph("履行期限：30日")
    res = parse("docx", saved(doc))
    assert [u["text"] for u in res["units"]] == [
        "合同",
        "借款人：王某",
        "付款安排",
        "履行期限",
        "2025年5月10日",
        "还款",
        "履行期限：30日",
    ]
    cells = res["units"][2:5]
    assert [c["location"]["column"] for c in cells] == [1, 1, 2]
    assert cells[0]["location"]["span"] == 2
    assert res["units"][-1]["location"]["path"] == ["合同", "还款"]
    assert res["units"][-1]["location"]["paragraph"] == 4
    assert not any("page" in u["location"] for u in res["units"])
    assert call("doc", b"not a Word file")["issues"][0]["severity"] == "BLOCK"


def xlsx_fixture():
    book = openpyxl.Workbook()
    s = book.active
    s.title = "流水"
    s.merge_cells("A1:C1")
    s["A1"] = "合并标题"
    s.append([123, datetime(2025, 1, 2), -123.4, '=DDE("other")', "=1+1"])
    s["A2"].number_format = "00000000"
    s["B2"].number_format = "yyyy-mm-dd"
    s["C2"].number_format = "0.00"
    s.row_dimensions[2].hidden = True
    s.column_dimensions["A"].hidden = True
    cells = book.create_sheet("其他")
    cells.append(["0012", "0123456798999999999"])
    # Preserve a real XML cached result. The intentionally wrong formula result proves no calculation.
    output = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(saved(book))) as z,
        zipfile.ZipFile(output, "w") as edited,
    ):
        for name in z.namelist():
            data = z.read(name)
            if name.endswith("sheet1.xml"):
                data = data.replace(b"<f>1+1</f><v></v>", b"<f>1+1</f><v>42</v>")
            edited.writestr(name, data)
    return output.getvalue()


def test_excel():
    result = parse("xlsx", xlsx_fixture())
    actual = [
        (u["location"]["sheet"], u["location"]["range"], u["text"])
        for u in result["units"]
    ]
    assert actual == [
        ("流水", "A1:C1", "合并标题"),
        ("流水", "A2", "00000123"),
        ("流水", "B2", "2025-01-02"),
        ("流水", "C2", "-123.40"),
        ("流水", "E2", "42"),
        ("其他", "A1", "0012"),
        ("其他", "B1", "0123456798999999999"),
    ]
    assert all(u["quality"]["hidden"] for u in result["units"][:5])
    assert result["units"][4]["quality"]["formula_cache"]
    assert result["units"][3]["quality"]["raw"] == "-123.4"
    assert result["issues"][0]["code"] == "FORMULA_UNCACHED"
    assert result["issues"][0]["location"]["cell"] == "D2"


def test_case_chat_schema():
    doc = json.loads((HERE / "wechat-example.json").read_text(encoding="utf-8"))

    def read(attachments=()):
        return parse("json", json.dumps(doc).encode(), attachments=attachments)

    raw = read()
    assert len(raw["units"]) == 3
    assert {i["code"] for i in raw["issues"]} == {
        "CHAT_TIME",
        "CHAT_MISSING",
        "CHAT_GAP",
    }
    m = doc["messages"][-1]
    foreign = str(uuid4())
    m["attachments"] = [foreign]
    assert foreign not in json.dumps(read())
    assert read([foreign])["units"][-1]["quality"]["attachments"] == [foreign]
    m["attachments"] = ["http://localhost/unauthorized"]
    assert "CHAT_REFERENCE" in {i["code"] for i in read()["issues"]}
    assert len(read()["units"]) == 2
    m["id"] = "a1"
    assert len(read()["units"]) == 1
    doc["version"] = "caseaxis.wechat.v0"
    assert not read()["units"]
    with pytest.raises(Rejected):
        parse("json", b'{"messages":[],"messages":[]}')


def group(key, result):
    return {
        "item_id": key,
        "run_id": key,
        "units": [dict(u, id=f"{key}-{i}") for i, u in enumerate(result["units"])],
    }


def test_classification():
    raw = "借款合同\n借款人：张某\n记录时间：2025年2月3日，发生日期：2024-02-02\n我没有收到50万元，更正为45万元。下个月支付。年利率3.65%。"
    result = parse("txt", raw.encode())
    by_kind = {}
    for unit in result["units"]:
        for c in unit["candidates"]:
            assert c["value"] == unit["text"][c["start"] : c["end"]]
            by_kind.setdefault(c["kind"], []).append(c)
    assert {
        "SPLIT",
        "PERSON",
        "DATE",
        "NEGATION",
        "CORRECTION",
        "RELATIVE_DATE",
        "EVENT",
        "ASSERTION",
        "INTEREST",
    } <= set(by_kind)
    assert [c["normalized"] for c in by_kind["AMOUNT"]] == ["500000", "450000"]
    assert [c["role"] for c in by_kind["DATE"]] == ["recorded", "event"]
    assert all("confirmed" not in c for u in result["units"] for c in u["candidates"])
    other = parse("txt", "收款人：张某\n转账40万元".encode())
    assert {"IDENTITY", "AMOUNT_DIFFERENCE"} <= {
        p["kind"] for p in compare_units([group("a", result), group("b", other)])
    }


def test_bank_statement():
    book = openpyxl.Workbook()
    sheet = book.active
    headers = [
        "交易日期",
        "交易金额",
        "币种",
        "付款方",
        "收款方",
        "账号",
        "摘要",
        "余额",
        "交易方向",
    ]
    sheet.append(headers)
    data = [
        "2025-08-01",
        "-200,000.00",
        "人民币",
        "甲",
        "乙",
        "00123456",
        "借款",
        "1,000,000.00",
        "支出",
    ]
    sheet.append(data)
    sheet.append(headers)
    sheet.append(data)
    sheet.append(["合计", 400000])
    raw = parse("xlsx", saved(book))
    txs = [u for u in raw["units"] if u["kind"] == "TRANSACTION"]
    assert len(txs) == 2
    assert any(i["code"] == "STATEMENT_REPEAT" for i in raw["issues"])
    tx = txs[0]
    assert len(tx["quality"]["fields"]) == 9
    assert tx["quality"]["fields"]["amount"]["normalized"] == "-200000.00"
    assert tx["quality"]["fields"]["account"]["raw"] == "00123456"
    assert tx["quality"]["fields"]["balance"]["location"]["cell"] == "H2"
    assert tx["location"]["range"] == "A2:I2"
    assert all(
        c["value"] == tx["text"][c["start"] : c["end"]] for c in tx["candidates"]
    )
    sheet["B2"] = "200000.00"
    sheet["I2"] = "收入"
    sheet.delete_rows(3, 3)
    other = parse("xlsx", saved(book))
    compare = lambda rows: compare_units([group("a", raw), group("b", rows)])
    assert "PAYMENT_MATCH" in {p["kind"] for p in compare(other)}
    sheet["D2"] = "丙"
    assert "PAYMENT_MATCH" not in {
        p["kind"] for p in compare(parse("xlsx", saved(book)))
    }


def test_deny_invalid():
    assert call("txt", b"\xff")["issues"][0]["code"] == "INPUT_INVALID"
    assert not call("pdf", b"invalid")["units"]
    assert not call("txt", b"test", url="file://test")["units"]
