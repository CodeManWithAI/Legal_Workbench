import sys
from pathlib import Path

import pytest
from docx import Document

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from legacy import OFFICE, check_doc, office_command
from protocol import Rejected
from run import parse


@pytest.mark.skipif(
    not OFFICE.is_file(), reason="未安装项目内 LibreOffice，旧版 Word 未验证"
)
def test_real_conversion(tmp_path):
    doc = Document()
    doc.add_heading("还款安排", 1)
    doc.add_paragraph("收款金额200000元")
    table = doc.add_table(2, 2)
    table.style = "Table Grid"
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "日期"
    table.cell(1, 0).text = "转账"
    table.cell(1, 1).text = "2025-04-03"
    src = tmp_path / "from-word.docx"
    doc.save(src)
    office_command(tmp_path, src, "doc:MS Word 97")
    data = src.with_suffix(".doc").read_bytes()
    result = parse("doc", data)
    assert [u["text"] for u in result["units"]] == [
        "还款安排",
        "收款金额200000元",
        "项目",
        "日期",
        "转账",
        "2025-04-03",
    ]
    assert result["units"][-1]["location"]["row"] == 2
    assert result["units"][-1]["location"]["column"] == 2
    assert all(u["quality"]["method"] == "CONVERTED" for u in result["units"])
    assert len(result["units"][0]["quality"]["converted_sha256"]) == 64
    assert all("page" not in u["location"] for u in result["units"])
    assert result["issues"][0]["code"] == "DOC_MAPPING"
    with pytest.raises(Rejected):
        check_doc(data + b"INCLUDEPICTURE")
