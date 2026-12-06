# haelen-pdf

A self-hosted PDF toolkit by [Haelen Labs](https://github.com/ryaniero). Run it on your own server and your documents never leave your infrastructure. Files are processed in memory and never written to disk.

## Tools

| Tool | What it does |
|---|---|
| Merge | Combine several PDFs into one |
| Split | One PDF per page range, returned as a ZIP (`1-3,4,5-`) |
| Compress | Recompress images and streams to shrink file size |
| Rotate | Rotate all pages or selected ranges by 90/180/270 |
| Reorder | Rebuild pages in any order (`3,1,2`, or `10-1` to reverse) |
| Watermark | Diagonal text stamp on every page |
| PDF → Images | Render each page to PNG or JPEG, returned as a ZIP |
| Images → PDF | One page per image, transparent images flattened onto white |

Every tool is available in the web UI and as a REST endpoint. Interactive API docs live at `/docs`.

## Run it

With Docker:

```bash
docker compose up -d
# open http://localhost:8080
```

Without Docker (Python 3.11+):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

## API example

```bash
curl -F "files=@a.pdf" -F "files=@b.pdf" http://localhost:8080/api/merge -o merged.pdf
curl -F "file=@doc.pdf" -F "ranges=1-2,3-" http://localhost:8080/api/split -o parts.zip
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `HAELEN_PDF_MAX_UPLOAD_MB` | `100` | Per-file upload limit |

## Development

```bash
pip install -r requirements-dev.txt
pytest -q
```

The PDF logic lives in `app/pdf_tools.py` as plain bytes-in, bytes-out functions; `app/main.py` is a thin FastAPI layer over it, and the UI in `app/static/` is plain HTML and JavaScript with no build step.

## Roadmap

- OCR for scanned PDFs
- AI tools: summarise a document, extract fields into JSON, ask questions about a PDF
- Password protect and unlock
- Batch jobs and an API key option for shared deployments

## License

MIT. Built on [pypdf](https://github.com/py-pdf/pypdf), [pikepdf](https://github.com/pikepdf/pikepdf), [pypdfium2](https://github.com/pypdfium2-team/pypdfium2), [img2pdf](https://gitlab.mister-muffin.de/josch/img2pdf), [Pillow](https://github.com/python-pillow/Pillow) and [ReportLab](https://www.reportlab.com/).
