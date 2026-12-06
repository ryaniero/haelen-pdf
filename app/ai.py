"""AI features: structured field extraction and summaries, powered by the
Anthropic Messages API. Disabled unless ANTHROPIC_API_KEY is set."""

from __future__ import annotations

import base64
import os
import re

import httpx
import pypdfium2 as pdfium

from .pdf_tools import PdfToolError

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.getenv("HAELEN_PDF_AI_MODEL", "claude-sonnet-5-5")
# Below this many characters of extractable text per page on average, the PDF
# is treated as scanned and sent as a document so the model can read the images.
MIN_TEXT_CHARS_PER_PAGE = 40
MAX_TEXT_CHARS = 150_000

PRESETS: dict[str, list[str]] = {
    "invoice": [
        "invoice_number", "invoice_date", "due_date", "vendor_name", "vendor_address",
        "customer_name", "currency", "subtotal", "tax", "total",
        "line_items (array of {description, quantity, unit_price, amount})",
    ],
    "receipt": ["merchant", "date", "currency", "total", "tax", "payment_method",
                "items (array of {name, price})"],
    "resume": ["full_name", "email", "phone", "location", "current_title",
               "years_experience", "skills (array of strings)",
               "work_history (array of {company, title, start, end})",
               "education (array of {institution, qualification, year})"],
    "contract": ["parties (array of strings)", "effective_date", "term", "governing_law",
                 "payment_terms", "termination_clause_summary", "renewal"],
}


class AIUnavailable(RuntimeError):
    pass


def enabled() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY"))


def _content_blocks(data: bytes) -> list[dict]:
    """Send extracted text when the PDF has a text layer, else the PDF itself."""
    try:
        doc = pdfium.PdfDocument(data)
    except Exception as exc:
        raise PdfToolError("File is not a readable PDF") from exc
    pages = []
    for i in range(len(doc)):
        tp = doc[i].get_textpage()
        pages.append(tp.get_text_range())
        tp.close()
    n = len(doc)
    doc.close()
    text = "\n\n".join(f"--- Page {i + 1} ---\n{t.strip()}" for i, t in enumerate(pages))
    if n and sum(len(t.strip()) for t in pages) / n >= MIN_TEXT_CHARS_PER_PAGE:
        return [{"type": "text", "text": f"<document>\n{text[:MAX_TEXT_CHARS]}\n</document>"}]
    return [{
        "type": "document",
        "source": {"type": "base64", "media_type": "application/pdf",
                   "data": base64.b64encode(data).decode()},
    }]


def _call(payload: dict) -> dict:
    """Single place that talks to the API, so tests can replace it."""
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise AIUnavailable("AI features are off. Set ANTHROPIC_API_KEY to enable them.")
    resp = httpx.post(
        API_URL,
        json=payload,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        timeout=120,
    )
    if resp.status_code != 200:
        raise AIUnavailable(f"AI provider returned {resp.status_code}: {resp.text[:300]}")
    return resp.json()


def _field_key(spec: str) -> str:
    """'line_items (array of {...})' -> 'line_items'."""
    key = re.split(r"[\s(]", spec.strip(), maxsplit=1)[0]
    return re.sub(r"[^A-Za-z0-9_]", "_", key)[:64]


def parse_fields(fields: str, preset: str) -> list[str]:
    if preset:
        if preset not in PRESETS:
            raise PdfToolError(f"Unknown preset {preset!r}. Options: {', '.join(PRESETS)}")
        specs = list(PRESETS[preset])
    else:
        specs = []
    # Split on commas that are not inside parentheses or braces.
    depth, cur = 0, ""
    for ch in fields:
        if ch in "({":
            depth += 1
        elif ch in ")}":
            depth -= 1
        if ch == "," and depth == 0:
            specs.append(cur)
            cur = ""
        else:
            cur += ch
    specs.append(cur)
    specs = [s.strip() for s in specs if s.strip()]
    seen, unique = set(), []
    for s in specs:
        k = _field_key(s)
        if k and k not in seen:
            seen.add(k)
            unique.append(s)
    if not unique:
        raise PdfToolError("List at least one field, or pick a preset")
    if len(unique) > 60:
        raise PdfToolError("Too many fields (max 60)")
    return unique


def extract(data: bytes, fields: str = "", preset: str = "") -> dict:
    specs = parse_fields(fields, preset)
    properties = {
        _field_key(s): {"description": s}
        for s in specs
    }
    tool = {
        "name": "record_fields",
        "description": "Record the values found in the document.",
        "input_schema": {"type": "object", "properties": properties,
                         "required": list(properties)},
    }
    prompt = (
        "Extract the listed fields from the document above and call record_fields. "
        "Copy values exactly as written; normalise dates to YYYY-MM-DD and amounts to plain "
        "numbers without currency symbols. Use null for anything the document does not "
        "state. Never guess or invent a value."
    )
    result = _call({
        "model": MODEL,
        "max_tokens": 4096,
        "tools": [tool],
        "tool_choice": {"type": "tool", "name": "record_fields"},
        "messages": [{"role": "user", "content": _content_blocks(data) + [{"type": "text", "text": prompt}]}],
    })
    for block in result.get("content", []):
        if block.get("type") == "tool_use":
            values = block.get("input", {})
            return {k: values.get(k) for k in properties}
    raise AIUnavailable("The model did not return structured fields")


def summarize(data: bytes, length: str = "short") -> dict:
    guide = {
        "short": "3 to 5 bullet points",
        "detailed": "a one-paragraph overview followed by the key points, figures, dates and obligations as bullets",
    }.get(length)
    if guide is None:
        raise PdfToolError("Length must be short or detailed")
    result = _call({
        "model": MODEL,
        "max_tokens": 2048,
        "messages": [{"role": "user", "content": _content_blocks(data) + [{
            "type": "text",
            "text": f"Summarise the document above as {guide}. Only state what the "
                    "document says. Plain text, no preamble.",
        }]}],
    })
    text = "".join(b.get("text", "") for b in result.get("content", []) if b.get("type") == "text")
    return {"summary": text.strip(), "model": result.get("model", MODEL)}
