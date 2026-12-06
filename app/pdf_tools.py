"""Core PDF operations. Every function takes bytes in and returns bytes out,
so the logic stays independent of the web layer and is easy to test."""

from __future__ import annotations

import io
import zipfile
from typing import Iterable

import img2pdf
import pikepdf
import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import Color
from reportlab.pdfgen import canvas


class PdfToolError(ValueError):
    """Raised for bad user input (invalid page ranges, unreadable files)."""


def _reader(data: bytes) -> PdfReader:
    try:
        return PdfReader(io.BytesIO(data))
    except Exception as exc:  # pypdf raises several error types
        raise PdfToolError("File is not a readable PDF") from exc


def _write(writer: PdfWriter) -> bytes:
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def parse_ranges(spec: str, page_count: int) -> list[list[int]]:
    """Parse "1-3,5,7-" into groups of zero-based page indexes.

    Each comma-separated part becomes one group. "7-" means page 7 to the end.
    """
    groups: list[list[int]] = []
    for part in (p.strip() for p in spec.split(",")):
        if not part:
            continue
        try:
            if "-" in part:
                start_s, end_s = part.split("-", 1)
                start = int(start_s) if start_s else 1
                end = int(end_s) if end_s else page_count
            else:
                start = end = int(part)
        except ValueError as exc:
            raise PdfToolError(f"Invalid page range: {part!r}") from exc
        if not (1 <= start <= end <= page_count):
            raise PdfToolError(
                f"Range {part!r} is outside pages 1-{page_count}"
            )
        groups.append(list(range(start - 1, end)))
    if not groups:
        raise PdfToolError("No pages selected")
    return groups


def merge(files: Iterable[bytes]) -> bytes:
    writer = PdfWriter()
    count = 0
    for data in files:
        for page in _reader(data).pages:
            writer.add_page(page)
        count += 1
    if count < 2:
        raise PdfToolError("Merging needs at least two PDFs")
    return _write(writer)


def split(data: bytes, ranges: str) -> bytes:
    """Split into one PDF per range; returns a ZIP archive."""
    reader = _reader(data)
    groups = parse_ranges(ranges, len(reader.pages))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, group in enumerate(groups, start=1):
            writer = PdfWriter()
            for idx in group:
                writer.add_page(reader.pages[idx])
            zf.writestr(f"part-{i}_pages-{group[0] + 1}-{group[-1] + 1}.pdf",
                        _write(writer))
    return buf.getvalue()


def reorder(data: bytes, order: str) -> bytes:
    """Rebuild the PDF with pages in the given order, e.g. "3,1,2" or "5-1"."""
    reader = _reader(data)
    n = len(reader.pages)
    indexes: list[int] = []
    for part in (p.strip() for p in order.split(",")):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                a_i, b_i = int(a), int(b)
            except ValueError as exc:
                raise PdfToolError(f"Invalid page range: {part!r}") from exc
            step = 1 if b_i >= a_i else -1
            seq = range(a_i, b_i + step, step)
        else:
            try:
                seq = [int(part)]
            except ValueError as exc:
                raise PdfToolError(f"Invalid page number: {part!r}") from exc
        for p in seq:
            if not 1 <= p <= n:
                raise PdfToolError(f"Page {p} is outside pages 1-{n}")
            indexes.append(p - 1)
    if not indexes:
        raise PdfToolError("No pages selected")
    writer = PdfWriter()
    for idx in indexes:
        writer.add_page(reader.pages[idx])
    return _write(writer)


def rotate(data: bytes, degrees: int, pages: str = "") -> bytes:
    if degrees % 90 != 0:
        raise PdfToolError("Rotation must be a multiple of 90 degrees")
    reader = _reader(data)
    n = len(reader.pages)
    targets = (
        {i for g in parse_ranges(pages, n) for i in g} if pages.strip() else set(range(n))
    )
    writer = PdfWriter()
    for i, page in enumerate(reader.pages):
        writer.add_page(page)
        if i in targets:
            writer.pages[-1].rotate(degrees)
    return _write(writer)


def compress(data: bytes, image_quality: int = 60) -> bytes:
    """Lossless stream compression plus JPEG re-encoding of large images."""
    try:
        pdf = pikepdf.open(io.BytesIO(data))
    except Exception as exc:
        raise PdfToolError("File is not a readable PDF") from exc
    with pdf:
        for page in pdf.pages:
            images = page.get_images() if hasattr(page, "get_images") else page.images
            for name, raw in list(images.items()):
                try:
                    pdf_image = pikepdf.PdfImage(raw)
                    pil = pdf_image.as_pil_image()
                except Exception:
                    continue  # unsupported image type; leave it alone
                if pil.width * pil.height < 64 * 64:
                    continue
                if pil.mode not in ("RGB", "L"):
                    pil = pil.convert("RGB")
                buf = io.BytesIO()
                pil.save(buf, "JPEG", quality=image_quality, optimize=True)
                if buf.tell() >= len(raw.read_raw_bytes()):
                    continue  # re-encoding would not help
                raw.write(buf.getvalue(), filter=pikepdf.Name.DCTDecode)
                raw.ColorSpace = (
                    pikepdf.Name.DeviceGray if pil.mode == "L" else pikepdf.Name.DeviceRGB
                )
                raw.BitsPerComponent = 8
                raw.Width, raw.Height = pil.width, pil.height
                for key in ("/DecodeParms", "/Decode"):
                    if key in raw:
                        del raw[key]
        out = io.BytesIO()
        pdf.save(
            out,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            recompress_flate=True,
        )
    result = out.getvalue()
    return result if len(result) < len(data) else data


def watermark(data: bytes, text: str, opacity: float = 0.15, font_size: int = 48) -> bytes:
    if not text.strip():
        raise PdfToolError("Watermark text is empty")
    if not 0 < opacity <= 1:
        raise PdfToolError("Opacity must be between 0 and 1")
    reader = _reader(data)
    writer = PdfWriter()
    stamps: dict[tuple[float, float], object] = {}
    for page in reader.pages:
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        if (w, h) not in stamps:
            buf = io.BytesIO()
            c = canvas.Canvas(buf, pagesize=(w, h))
            c.setFillColor(Color(0.4, 0.4, 0.4, alpha=opacity))
            c.setFont("Helvetica-Bold", font_size)
            c.translate(w / 2, h / 2)
            c.rotate(45)
            c.drawCentredString(0, 0, text)
            c.save()
            stamps[(w, h)] = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
        writer.add_page(page)
        writer.pages[-1].merge_page(stamps[(w, h)])
    return _write(writer)


def pdf_to_images(data: bytes, fmt: str = "png", dpi: int = 150) -> bytes:
    """Render every page to an image; returns a ZIP archive."""
    fmt = fmt.lower()
    if fmt not in ("png", "jpeg", "jpg"):
        raise PdfToolError("Format must be png or jpeg")
    if not 36 <= dpi <= 600:
        raise PdfToolError("DPI must be between 36 and 600")
    try:
        doc = pdfium.PdfDocument(data)
    except Exception as exc:
        raise PdfToolError("File is not a readable PDF") from exc
    ext = "png" if fmt == "png" else "jpg"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i in range(len(doc)):
            pil = doc[i].render(scale=dpi / 72).to_pil()
            img_buf = io.BytesIO()
            if ext == "png":
                pil.save(img_buf, "PNG", optimize=True)
            else:
                pil.convert("RGB").save(img_buf, "JPEG", quality=90)
            zf.writestr(f"page-{i + 1:03d}.{ext}", img_buf.getvalue())
    doc.close()
    return buf.getvalue()


def images_to_pdf(images: Iterable[bytes]) -> bytes:
    prepared: list[bytes] = []
    for data in images:
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
        except Exception as exc:
            raise PdfToolError("One of the files is not a readable image") from exc
        # img2pdf embeds JPEG/PNG losslessly but rejects alpha channels.
        if img.mode in ("RGBA", "LA", "P") or img.format not in ("JPEG", "PNG"):
            flat = Image.new("RGB", img.size, "white")
            rgba = img.convert("RGBA")
            flat.paste(rgba, mask=rgba.split()[-1])
            out = io.BytesIO()
            flat.save(out, "PNG")
            prepared.append(out.getvalue())
        else:
            prepared.append(data)
    if not prepared:
        raise PdfToolError("No images uploaded")
    return img2pdf.convert(prepared)


def page_count(data: bytes) -> int:
    return len(_reader(data).pages)
