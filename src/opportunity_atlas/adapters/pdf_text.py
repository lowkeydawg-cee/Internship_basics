"""Bounded text extraction from an official announcement PDF.

PDFs are untrusted input: the size and page count are capped, every parser error becomes
an explicit failure, and the text is only ever treated as data.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass

MAX_PDF_BYTES = 5_000_000
MAX_PDF_PAGES = 12
MAX_PDF_CHARS = 60_000


@dataclass(frozen=True)
class PdfText:
    text: str | None
    error: str | None = None
    pages_read: int = 0
    truncated: bool = False


def looks_like_pdf(content: bytes, content_type: str = "") -> bool:
    return content[:5] == b"%PDF-" or "application/pdf" in content_type.lower()


def extract_pdf_text(content: bytes) -> PdfText:
    """Layout-preserving text of the first pages, or an explicit error. Never raises."""
    if len(content) > MAX_PDF_BYTES:
        return PdfText(None, f"PDF larger than {MAX_PDF_BYTES} bytes; not read")
    if not looks_like_pdf(content):
        return PdfText(None, "not a PDF")
    # pypdf logs warnings for malformed files; they are expected for untrusted input.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content), strict=False)
        if reader.is_encrypted:
            return PdfText(None, "PDF is encrypted; not read")
        parts: list[str] = []
        pages = reader.pages
        n = min(len(pages), MAX_PDF_PAGES)
        for i in range(n):
            parts.append(pages[i].extract_text(extraction_mode="layout") or "")
            if sum(len(p) for p in parts) > MAX_PDF_CHARS:
                break
    except Exception as exc:
        return PdfText(None, f"PDF could not be read: {type(exc).__name__}")
    text = "\n".join(parts)
    truncated = len(pages) > n or len(text) > MAX_PDF_CHARS
    return PdfText(text[:MAX_PDF_CHARS], None, len(parts), truncated)
