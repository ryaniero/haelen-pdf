import io
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from app.main import app

client = TestClient(app)


def make_pdf(pages: int, with_image: bool = False) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(595, 842))
    for i in range(pages):
        c.drawString(72, 760, f"Page {i + 1}")
        if with_image:
            img = Image.effect_noise((600, 600), 80).convert("RGB")
            ib = io.BytesIO()
            img.save(ib, "PNG")
            ib.seek(0)
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(ib), 72, 100, 400, 400)
        c.showPage()
    c.save()
    return buf.getvalue()


def texts(pdf: bytes) -> list[str]:
    return [p.extract_text().strip() for p in PdfReader(io.BytesIO(pdf)).pages]


def pdf_file(data: bytes, name: str = "a.pdf"):
    return (name, data, "application/pdf")


def test_health():
    assert client.get("/api/health").json()["status"] == "ok"


def test_index_served():
    r = client.get("/")
    assert r.status_code == 200 and "haelen" in r.text


def test_merge():
    r = client.post("/api/merge", files=[("files", pdf_file(make_pdf(2))),
                                         ("files", pdf_file(make_pdf(3)))])
    assert r.status_code == 200
    assert len(texts(r.content)) == 5


def test_merge_needs_two():
    r = client.post("/api/merge", files=[("files", pdf_file(make_pdf(1)))])
    assert r.status_code == 400


def test_split():
    r = client.post("/api/split", files={"file": pdf_file(make_pdf(5))}, data={"ranges": "1-2,3,4-"})
    assert r.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    parts = sorted(zf.namelist())
    assert len(parts) == 3
    assert [len(texts(zf.read(n))) for n in parts] == [2, 1, 2]


@pytest.mark.parametrize("bad", ["0-2", "4-9", "abc", "3-1", ""])
def test_split_bad_ranges(bad):
    r = client.post("/api/split", files={"file": pdf_file(make_pdf(5))}, data={"ranges": bad or ","})
    assert r.status_code in (400, 422)


def test_reorder_and_reverse():
    r = client.post("/api/reorder", files={"file": pdf_file(make_pdf(3))}, data={"order": "3,1,2"})
    assert texts(r.content) == ["Page 3", "Page 1", "Page 2"]
    r = client.post("/api/reorder", files={"file": pdf_file(make_pdf(3))}, data={"order": "3-1"})
    assert texts(r.content) == ["Page 3", "Page 2", "Page 1"]


def test_rotate_some_pages():
    r = client.post("/api/rotate", files={"file": pdf_file(make_pdf(3))},
                    data={"degrees": "90", "pages": "2"})
    rots = [p.rotation for p in PdfReader(io.BytesIO(r.content)).pages]
    assert rots == [0, 90, 0]


def test_rotate_rejects_odd_angle():
    r = client.post("/api/rotate", files={"file": pdf_file(make_pdf(1))}, data={"degrees": "45"})
    assert r.status_code == 400


def test_compress_shrinks_image_pdf():
    original = make_pdf(2, with_image=True)
    r = client.post("/api/compress", files={"file": pdf_file(original)}, data={"quality": "40"})
    assert r.status_code == 200
    assert int(r.headers["X-Compressed-Size"]) < len(original)
    assert len(texts(r.content)) == 2


def test_watermark():
    r = client.post("/api/watermark", files={"file": pdf_file(make_pdf(2))},
                    data={"text": "CONFIDENTIAL"})
    assert r.status_code == 200
    assert all("CONFIDENTIAL" in t for t in texts(r.content))


def test_pdf_to_images():
    r = client.post("/api/pdf-to-images", files={"file": pdf_file(make_pdf(2))},
                    data={"fmt": "png", "dpi": "72"})
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert zf.namelist() == ["page-001.png", "page-002.png"]
    img = Image.open(io.BytesIO(zf.read("page-001.png")))
    assert img.size == (595, 842)


def test_images_to_pdf_handles_alpha():
    def img(mode):
        b = io.BytesIO()
        Image.new(mode, (200, 100), (10, 20, 30, 128) if mode == "RGBA" else (10, 20, 30)).save(b, "PNG")
        return b.getvalue()
    r = client.post("/api/images-to-pdf", files=[("files", ("a.png", img("RGB"), "image/png")),
                                                 ("files", ("b.png", img("RGBA"), "image/png"))])
    assert r.status_code == 200
    assert len(PdfReader(io.BytesIO(r.content)).pages) == 2


def test_garbage_input_is_400():
    r = client.post("/api/reorder", files={"file": pdf_file(b"not a pdf")}, data={"order": "1"})
    assert r.status_code == 400
