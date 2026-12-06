"""HTTP API and web UI for haelen-pdf."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles

from . import ai, pdf_tools
from .pdf_tools import PdfToolError

MAX_UPLOAD_MB = int(os.getenv("HAELEN_PDF_MAX_UPLOAD_MB", "100"))
STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title="haelen-pdf",
    version="0.2.0",
    description="Self-hosted PDF toolkit. Files are processed in memory and never stored.",
)


async def _read(upload: UploadFile) -> bytes:
    data = await upload.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"{upload.filename} is larger than {MAX_UPLOAD_MB} MB")
    if not data:
        raise HTTPException(400, f"{upload.filename} is empty")
    return data


def _pdf(data: bytes, name: str) -> Response:
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _zip(data: bytes, name: str) -> Response:
    return Response(
        data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except PdfToolError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ai.AIUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": app.version, "ai_enabled": ai.enabled()}


@app.post("/api/merge")
async def merge(files: Annotated[list[UploadFile], File()]):
    datas = [await _read(f) for f in files]
    return _pdf(_run(pdf_tools.merge, datas), "merged.pdf")


@app.post("/api/split")
async def split(file: Annotated[UploadFile, File()], ranges: Annotated[str, Form()]):
    return _zip(_run(pdf_tools.split, await _read(file), ranges), "split.zip")


@app.post("/api/reorder")
async def reorder(file: Annotated[UploadFile, File()], order: Annotated[str, Form()]):
    return _pdf(_run(pdf_tools.reorder, await _read(file), order), "reordered.pdf")


@app.post("/api/rotate")
async def rotate(
    file: Annotated[UploadFile, File()],
    degrees: Annotated[int, Form()] = 90,
    pages: Annotated[str, Form()] = "",
):
    return _pdf(_run(pdf_tools.rotate, await _read(file), degrees, pages), "rotated.pdf")


@app.post("/api/compress")
async def compress(
    file: Annotated[UploadFile, File()],
    quality: Annotated[int, Form(ge=10, le=95)] = 60,
):
    data = await _read(file)
    out = _run(pdf_tools.compress, data, quality)
    resp = _pdf(out, "compressed.pdf")
    resp.headers["X-Original-Size"] = str(len(data))
    resp.headers["X-Compressed-Size"] = str(len(out))
    return resp


@app.post("/api/watermark")
async def watermark(
    file: Annotated[UploadFile, File()],
    text: Annotated[str, Form()],
    opacity: Annotated[float, Form()] = 0.15,
    font_size: Annotated[int, Form(ge=8, le=200)] = 48,
):
    out = _run(pdf_tools.watermark, await _read(file), text, opacity, font_size)
    return _pdf(out, "watermarked.pdf")


@app.post("/api/pdf-to-images")
async def pdf_to_images(
    file: Annotated[UploadFile, File()],
    fmt: Annotated[str, Form()] = "png",
    dpi: Annotated[int, Form()] = 150,
):
    return _zip(_run(pdf_tools.pdf_to_images, await _read(file), fmt, dpi), "pages.zip")


@app.post("/api/images-to-pdf")
async def images_to_pdf(files: Annotated[list[UploadFile], File()]):
    datas = [await _read(f) for f in files]
    return _pdf(_run(pdf_tools.images_to_pdf, datas), "images.pdf")


@app.get("/api/ai/presets")
def ai_presets() -> dict:
    return ai.PRESETS


@app.post("/api/ai/extract")
async def ai_extract(
    file: Annotated[UploadFile, File()],
    fields: Annotated[str, Form()] = "",
    preset: Annotated[str, Form()] = "",
):
    """Pull named fields out of a PDF as JSON. Give a preset, a comma-separated
    field list, or both (the list adds to the preset)."""
    data = await _read(file)
    # The API call blocks for several seconds; keep it off the event loop.
    return await run_in_threadpool(_run, ai.extract, data, fields, preset)


@app.post("/api/ai/summarize")
async def ai_summarize(
    file: Annotated[UploadFile, File()],
    length: Annotated[str, Form()] = "short",
):
    data = await _read(file)
    return await run_in_threadpool(_run, ai.summarize, data, length)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
