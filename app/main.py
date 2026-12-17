"""
FastAPI backend for the AI Document Extractor.

Endpoints:
  GET  /                      the web UI (static/index.html)
  GET  /api/health            status and mode (local-rules or openai)
  POST /api/extract/file      upload a PDF/TXT/MD file -> structured JSON
  POST /api/extract/text      {"text": "..."} -> structured JSON
  POST /api/sample/{name}     extract a built-in sample (invoice | contract)

Run it with:  uvicorn app.main:app --reload
Then open:    http://127.0.0.1:8000
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .documents import SUPPORTED_EXTENSIONS, load_document_text
from .extractor import current_mode, extract

BASE_DIR = Path(__file__).resolve().parent.parent
INDEX_HTML = BASE_DIR / "static" / "index.html"
SAMPLES = {
    "invoice": BASE_DIR / "sample" / "sample_invoice.txt",
    "contract": BASE_DIR / "sample" / "sample_contract.txt",
}
MAX_TEXT_CHARS = 100_000

app = FastAPI(title="AI Document Extractor", version="1.0.0")


class TextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    filename: str = "pasted-text"


@app.get("/")
def home() -> FileResponse:
    return FileResponse(INDEX_HTML)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "mode": current_mode(),  # "local-rules" (no key) or "openai"
        "samples": sorted(SAMPLES),
    }


@app.post("/api/extract/file")
async def extract_file(file: UploadFile = File(...)) -> dict:
    filename = file.filename or "document"
    if not filename.lower().endswith(SUPPORTED_EXTENSIONS):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported file type. Please upload one of: "
                f"{', '.join(SUPPORTED_EXTENSIONS)}"
            ),
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")
    try:
        text = load_document_text(filename, data)
    except Exception as error:  # unreadable/corrupt file
        raise HTTPException(
            status_code=400, detail=f"Could not read '{filename}': {error}"
        ) from error
    if not text.strip():
        raise HTTPException(
            status_code=400,
            detail=f"No readable text found in '{filename}'. "
            "Scanned-image PDFs need OCR, which this app does not do yet.",
        )
    return extract(text[:MAX_TEXT_CHARS], filename=filename)


@app.post("/api/extract/text")
def extract_text(request: TextRequest) -> dict:
    if not request.text.strip():
        raise HTTPException(status_code=400, detail="Please paste some document text.")
    return extract(request.text, filename=request.filename)


@app.post("/api/sample/{name}")
def extract_sample(name: str) -> dict:
    path = SAMPLES.get(name.lower())
    if path is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown sample '{name}'. Available: {', '.join(sorted(SAMPLES))}",
        )
    return extract(path.read_text(encoding="utf-8"), filename=path.name)
