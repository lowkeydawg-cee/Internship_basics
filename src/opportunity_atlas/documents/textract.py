"""Safe text extraction from untrusted documents (official PDFs, uploaded CVs).

Type is decided by magic bytes, never by file name. Sizes, pages and decompressed
bytes are capped so a hostile file cannot exhaust memory. Nothing is executed:
PDF JavaScript, forms and attachments are ignored; DOCX macros are never read.
Extracted text is data for deterministic parsers, never instructions.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass

from defusedxml import ElementTree

MAX_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGES = 30
MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ExtractionError(ValueError):
    """The file is not a supported, safe document."""


@dataclass(frozen=True)
class ExtractedText:
    kind: str  # pdf | docx | text
    text: str
    pages: int = 1
    truncated: bool = False


def sniff(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        return "docx"
    try:
        data[:4096].decode("utf-8")
    except UnicodeDecodeError:
        return "unknown"
    return "text" if b"\x00" not in data[:4096] else "unknown"


def _pdf(data: bytes) -> ExtractedText:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ExtractionError("encrypted PDFs are not read")
        pages = reader.pages
        count = len(pages)
        texts = [(pages[i].extract_text() or "") for i in range(min(count, MAX_PDF_PAGES))]
    except ExtractionError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ExtractionError(f"unreadable PDF: {type(exc).__name__}") from exc
    return ExtractedText("pdf", "\n".join(texts), count, count > MAX_PDF_PAGES)


def _docx(data: bytes) -> ExtractedText:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            info = zf.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise ExtractionError("document.xml is too large (possible zip bomb)")
            with zf.open(info) as fh:
                xml = fh.read(MAX_DOCX_XML_BYTES + 1)
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ExtractionError("not a Word .docx file") from exc
    if len(xml) > MAX_DOCX_XML_BYTES:
        raise ExtractionError("document.xml is too large (possible zip bomb)")
    try:
        root = ElementTree.fromstring(xml)  # defusedxml: no entities, no external refs
    except Exception as exc:  # defusedxml raises several types; all mean "refuse"
        raise ExtractionError(f"unsafe or broken Word XML: {type(exc).__name__}") from exc
    lines = []
    for para in root.iter(f"{_W}p"):
        lines.append("".join(t.text or "" for t in para.iter(f"{_W}t")))
    return ExtractedText("docx", "\n".join(lines))


def extract_text(data: bytes) -> ExtractedText:
    if len(data) > MAX_BYTES:
        raise ExtractionError(f"file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    kind = sniff(data)
    if kind == "pdf":
        out = _pdf(data)
    elif kind == "docx":
        out = _docx(data)
    elif kind == "text":
        out = ExtractedText("text", data.decode("utf-8", errors="replace"))
    else:
        raise ExtractionError("only PDF, Word (.docx) and plain-text files are read")
    text = re.sub("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", out.text)
    truncated = out.truncated or len(text) > MAX_TEXT_CHARS
    return ExtractedText(out.kind, text[:MAX_TEXT_CHARS], out.pages, truncated)
