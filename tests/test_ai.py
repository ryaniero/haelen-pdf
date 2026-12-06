import io

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from app import ai
from app.main import app

client = TestClient(app)


def invoice_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 760, "INVOICE INV-2041   Date: 3 Dec 2026")
    c.drawString(72, 740, "Vendor: Haelen Labs Pte Ltd, Singapore")
    c.drawString(72, 720, "Total due: SGD 4,280.00")
    c.showPage()
    c.save()
    return buf.getvalue()


def blank_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture
def fake_api(monkeypatch):
    """Replace the network call; record what would have been sent."""
    calls = []

    def fake_call(payload):
        calls.append(payload)
        if "tools" in payload:
            props = payload["tools"][0]["input_schema"]["properties"]
            values = {k: None for k in props}
            values.update({"invoice_number": "INV-2041", "total": 4280.0, "currency": "SGD"})
            values["hallucinated_extra"] = "should be dropped"
            return {"content": [{"type": "tool_use", "name": "record_fields", "input": values}]}
        return {"model": "test-model", "content": [{"type": "text", "text": "- Invoice for SGD 4,280\n"}]}

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(ai, "_call", fake_call)
    return calls


def post(path, data, pdf=None):
    return client.post(path, files={"file": ("doc.pdf", pdf or invoice_pdf(), "application/pdf")}, data=data)


def test_health_reports_ai_flag(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert client.get("/api/health").json()["ai_enabled"] is False
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert client.get("/api/health").json()["ai_enabled"] is True


def test_ai_off_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = post("/api/ai/extract", {"fields": "total"})
    assert r.status_code == 503
    assert "ANTHROPIC_API_KEY" in r.json()["detail"]


def test_extract_custom_fields(fake_api):
    r = post("/api/ai/extract", {"fields": "invoice_number, total, line_items (array of {desc, amount})"})
    assert r.status_code == 200
    body = r.json()
    assert body == {"invoice_number": "INV-2041", "total": 4280.0, "line_items": None}
    sent = fake_api[0]
    assert sent["tool_choice"] == {"type": "tool", "name": "record_fields"}
    # Text layer present, so text is sent rather than the raw PDF.
    first = sent["messages"][0]["content"][0]
    assert first["type"] == "text" and "INV-2041" in first["text"]


def test_extract_preset_plus_extra(fake_api):
    r = post("/api/ai/extract", {"preset": "invoice", "fields": "po_number"})
    assert r.status_code == 200
    keys = list(r.json())
    assert keys[0] == "invoice_number" and keys[-1] == "po_number"
    assert "line_items" in keys


def test_scanned_pdf_sent_as_document(fake_api):
    post("/api/ai/extract", {"fields": "total"}, pdf=blank_pdf())
    first = fake_api[0]["messages"][0]["content"][0]
    assert first["type"] == "document"
    assert first["source"]["media_type"] == "application/pdf"


def test_extract_validation(fake_api):
    assert post("/api/ai/extract", {"fields": " , "}).status_code == 400
    assert post("/api/ai/extract", {"preset": "nope"}).status_code == 400


def test_summarize(fake_api):
    r = post("/api/ai/summarize", {"length": "detailed"})
    assert r.status_code == 200
    assert r.json()["summary"].startswith("- Invoice")
    assert post("/api/ai/summarize", {"length": "epic"}).status_code == 400


def test_parse_fields_respects_nesting():
    specs = ai.parse_fields("a, items (array of {x, y}), b", "")
    assert [ai._field_key(s) for s in specs] == ["a", "items", "b"]


def test_presets_endpoint():
    assert "invoice" in client.get("/api/ai/presets").json()
