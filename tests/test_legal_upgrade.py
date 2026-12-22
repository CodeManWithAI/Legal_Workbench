"""合成原件升级演练。读回对象并比较预算和案件。"""

from hashlib import sha256

from sqlalchemy import text

from database.migrate import migrate
from scripts import serve
from tests.test_case_commands import info
from tests.test_intake_originals import row
from tests.test_legal import send


def test_desktop_legal_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "ROOT", tmp_path)
    monkeypatch.delenv("CASEAXIS_LEGAL_MCP", raising=False)
    assert "CASEAXIS_LEGAL_MCP" not in serve.api_env("caseaxis", 18080)
    (tmp_path / ".local").mkdir()
    (tmp_path / ".local/legal.enabled").write_text("1", encoding="ascii")
    assert serve.api_env("caseaxis", 18080)["CASEAXIS_LEGAL_MCP"] == "enabled"
    assert "CASEAXIS_LEGAL_MCP" not in serve.api_env("caseaxis_test_ai_lab", 18186)
    monkeypatch.setenv("CASEAXIS_LEGAL_MCP", "disabled")
    assert serve.api_env("caseaxis", 18080)["CASEAXIS_LEGAL_MCP"] == "disabled"


def test_legal_migration(kit, space, monkeypatch):
    lead, _, case, _, paths, _ = kit
    name, db = space
    assert name.startswith("caseaxis_test_")
    migrate(name, "v13_retrieval")
    monkeypatch.delenv("CASEAXIS_LEGAL_MCP", raising=False)

    def snapshot():
        originals = []
        for path in paths:
            version = row(lead, path)["file_version_id"]
            response = lead.client.get(path + "/original?file_version_id=" + version)
            assert response.status_code == 200 and response.content
            originals.append((version, sha256(response.content).hexdigest()))
        with db.begin() as conn:
            ledger = [
                conn.execute(text(f"SELECT * FROM {table} ORDER BY 1")).all()
                for table in (
                    "case_file",
                    "budget_account",
                    "budget_hold",
                    "usage_entry",
                )
            ]
        return originals, ledger

    before = snapshot()
    migrate(name, "v14_legal")
    assert info(lead, case + "/legal/status")["state"] == "未配置"
    assert not send(lead, case + "/legal")["can_send"]
    assert snapshot() == before
