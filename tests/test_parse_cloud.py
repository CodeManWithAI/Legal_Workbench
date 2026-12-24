"""合成数据，固定网络边界。严禁访问供应商。"""

import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from caseaxis import parse_cloud, parse_jobs, parse_providers
from reportlab.pdfgen.canvas import Canvas

from database.migrate import migrate
from tests import test_parsing as parsing
from tests.test_intake_flow import headers, info, manifest


def test_quality_and_protection():
    item = SimpleNamespace(ext="pdf", sensitivity="L1", profile="mineru-hybrid")
    out = {"units": [{"text": "正常", "kind": "OCR", "quality": {"confidence": 0.95}}]}
    assert parse_cloud.decision(item, "1", out) == "local"
    out["units"][0]["quality"]["confidence"] = 0.65
    assert parse_cloud.decision(item, "1", out) == "send"
    item.sensitivity = "L2"
    assert parse_cloud.decision(item, "1", out) == "private"
    item.sensitivity = "L1"
    out["units"][0]["text"] = "身份证号码"
    assert parse_cloud.decision(item, "1", out) == "private"
    with pytest.raises(ValueError):
        parse_providers.request(
            "PUT",
            "https://example.org/path",
            "mineru.oss-cn-shanghai.aliyuncs.com",
            b"x",
        )
    assert (
        parse_providers.block_text(
            {
                "type": "table",
                "table_body": "<table><tr><td>A</td><td>B</td></tr></table>",
            }
        )
        == "A\tB"
    )


def test_omni(monkeypatch):
    def request(method, url, host, body, token):
        assert body["stream"] and body["modalities"] == ["text"]
        assert body["messages"][0]["content"][0]["type"] == "input_audio"
        return b'data: {"choices":[{"delta":{"content":"test"}}]}\n\ndata: [DONE]\n'

    monkeypatch.setattr(parse_providers, "request", request)
    assert parse_providers.omni("test", "wav", b"x", lambda: None) == "test"


def test_mineru_batch(accounts, space, runtime, monkeypatch):
    migrate(space[0], "v22_parse_routes")
    migrate(space[0], "v22_parse_routes")

    def low(lead, files):
        result = manifest(lead, files)
        result["items"][0]["sensitivity"] = "L1"
        return result

    monkeypatch.setattr(parsing, "manifest", low)
    pdf = io.BytesIO()
    page = Canvas(pdf)
    page.drawString(70, 700, "Sample 123")
    page.save()
    lead, _, root, body, _ = parsing.receive(
        accounts, runtime, monkeypatch, [("sample.pdf", pdf.getvalue())]
    )
    cid = root.split("/")[-2]
    monkeypatch.setenv("CASEAXIS_PARSE_CASES", cid)
    monkeypatch.setenv("CASEAXIS_PARSE_FREE_ONLY", "mineru")
    monkeypatch.setenv("MINERU_TOKEN", "fake")
    option = info(lead, root + "/options")["items"][0]
    assert option["provider"] == "mineru"
    body.update(local_only=False, mode="cloud", routes={option["item_id"]: "mineru"})

    def rejected():
        assert (
            lead.client.post(
                root + "/batches", headers=headers(lead), json=body
            ).status_code
            == 422
        )

    rejected()
    body["confirmed"] = True
    monkeypatch.setenv("CASEAXIS_PARSE_CASES", "")
    rejected()
    monkeypatch.setenv("CASEAXIS_PARSE_CASES", cid)
    calls = []

    def request(method, url, host, body=None, token=None):
        calls.append(method)
        if method == "POST":
            return json.dumps(
                {
                    "code": 0,
                    "data": {
                        "batch_id": "abcd",
                        "file_urls": [
                            "https://mineru.oss-cn-shanghai.aliyuncs.com/upload"
                        ],
                    },
                }
            ).encode()
        if method == "PUT":
            assert body.startswith(b"\x89PNG") and token is None
            return b""
        if token:
            return json.dumps(
                {
                    "code": 0,
                    "data": {
                        "extract_result": [
                            {
                                "state": "done",
                                "full_zip_url": "https://cdn-mineru.openxlab.org.cn/demo.zip",
                            }
                        ]
                    },
                }
            ).encode()
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr(
                "demo_content_list.json",
                json.dumps(
                    [
                        {
                            "type": "text",
                            "text": "synthetic cloud",
                            "bbox": [50, 50, 600, 100],
                            "page_idx": 0,
                        }
                    ]
                ),
            )
        return buf.getvalue()

    monkeypatch.setattr(parse_providers, "request", request)
    run = parsing.start(lead, root, body)["runs"][0]["id"]
    assert parse_jobs.process_one(runtime)
    result = info(lead, root + "/runs/" + run)
    assert result["status"] == "SUCCEEDED", (result["reason"], calls)
    assert result["units"][0]["text"] == "synthetic cloud"
    assert calls == ["POST", "PUT", "GET", "GET"]
    usage = info(lead, root + "/usage")
    assert usage["items"][0]["dispatches"] == 1
    assert usage["actual_cost"] is None
    assert result["units"][0]["quality"]["method"] == "MINERU_VLM"
    url = root + "/runs/" + run + "/reparse"
    replay = lead.client.post(
        url,
        headers=headers(lead, result["revision"]),
        json={
            "local_only": False,
            "mode": "manual",
            "routes": body["routes"],
            "confirmed": True,
        },
    )
    assert replay.status_code in (200, 202)
    monkeypatch.setenv("CASEAXIS_PARSE_CASES", "")
    assert parse_jobs.process_one(runtime)
    stopped = info(lead, root + "/runs/" + replay.json()["data"]["id"])
    assert stopped["reason"] == "CLOUD_DENIED"
    assert not stopped["can_retry"] and calls == ["POST", "PUT", "GET", "GET"]
    assert info(lead, root + "/runs/" + run)["units"][0]["text"] == "synthetic cloud"
