"""
Document loading: turn an uploaded file into plain text.

Supported types: PDF (.pdf), plain text (.txt), Markdown (.md).
PDFs are read page by page and joined, so extraction sees the whole
document in reading order.
"""

from __future__ import annotations

import io

SUPPORTED_EXTENSIONS = (".pdf", ".txt", ".md")


def load_document_text(filename: str, data: bytes) -> str:
    """Parse one uploaded file and return its text."""
    lower = filename.lower()
    if lower.endswith(".pdf"):
        return _load_pdf(data)
    if lower.endswith((".txt", ".md")):
        return data.decode("utf-8", errors="replace")
    raise ValueError(
        f"Unsupported file type for '{filename}'. "
        f"Please upload one of: {', '.join(SUPPORTED_EXTENSIONS)}"
    )


def _load_pdf(data: bytes) -> str:
    # Imported here so the app still starts if pypdf is missing and
    # the user only uploads .txt/.md files or pastes text.
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = [(page.extract_text() or "") for page in reader.pages]
    return "\n".join(pages)
