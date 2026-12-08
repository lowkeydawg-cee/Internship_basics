"""Text from an uploaded CV (PDF, DOCX or plain text), with hard limits.

The upload is untrusted: size, file type and (for DOCX) the unpacked size are capped,
every parser failure becomes an explicit error, and the text is only ever data.
Contact details are redacted before anything is stored or shown.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass

from defusedxml import ElementTree

from opportunity_atlas.adapters.pdf_text import extract_pdf_text

MAX_CV_BYTES = 5_000_000
MAX_DOCX_XML_BYTES = 5_000_000
MAX_CV_CHARS = 40_000
ALLOWED_SUFFIXES = (".pdf", ".docx", ".txt", ".md")

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Phone numbers: +250 788 123 456, 0788123456, (078) 812-3456 ...
_PHONE = re.compile(r"(?<![\w/.-])(?:\+?\d[\d\s().-]{7,}\d)(?![\w/-])")
_ID_NUMBER = re.compile(
    r"(?i)\b(?:national id|id no\.?|passport(?: no\.?)?)\s*[:#]?\s*[A-Z0-9 ]{6,20}"
)


_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_INLINE_WS = re.compile(r"[^\S\n]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def _normalize(text: str) -> str:
    text = _ZERO_WIDTH.sub("", unicodedata.normalize("NFKC", text))
    text = "\n".join(_INLINE_WS.sub(" ", line).strip() for line in text.splitlines())
    return _BLANK_LINES.sub("\n", text).strip()


@dataclass(frozen=True)
class CvText:
    text: str | None
    error: str | None = None
    redactions: int = 0


def redact(text: str) -> tuple[str, int]:
    """Replace e-mail addresses, phone numbers and ID numbers. Matching never needs them."""
    count = 0

    def sub(pattern: re.Pattern[str], label: str, t: str) -> str:
        nonlocal count
        t, n = pattern.subn(label, t)
        count += n
        return t

    text = sub(_EMAIL, "[email removed]", text)
    text = sub(_ID_NUMBER, "[ID number removed]", text)
    # Years ("2024 - 2028") and year ranges must survive; only long digit runs go.
    text = _PHONE.sub(
        lambda m: m.group(0) if len(re.sub(r"\D", "", m.group(0))) < 9 else "[phone removed]",
        text,
    )
    count += text.count("[phone removed]")
    return text, count


def _docx_text(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise ValueError("document.xml too large")
        root = ElementTree.fromstring(z.read(info))
    lines: list[str] = []
    for para in root.iter(f"{_W}p"):
        runs = [t.text or "" for t in para.iter(f"{_W}t")]
        lines.append("".join(runs))
    return "\n".join(lines)


def cv_text(filename: str, content: bytes) -> CvText:
    name = filename.lower().strip()
    if not name.endswith(ALLOWED_SUFFIXES):
        return CvText(None, "unsupported file type; upload a PDF, DOCX or TXT file")
    if not content:
        return CvText(None, "the file is empty")
    if len(content) > MAX_CV_BYTES:
        return CvText(None, f"the file is larger than {MAX_CV_BYTES // 1_000_000} MB")
    raw: str
    if name.endswith(".pdf"):
        pdf = extract_pdf_text(content)
        if pdf.error or pdf.text is None:
            return CvText(None, pdf.error or "PDF could not be read")
        raw = pdf.text
        if len(raw.strip()) < 20:
            return CvText(None, "this PDF is a scanned image with no text; upload a text PDF")
    elif name.endswith(".docx"):
        try:
            raw = _docx_text(content)
        except (zipfile.BadZipFile, KeyError, ValueError, ElementTree.ParseError) as exc:
            return CvText(None, f"DOCX could not be read: {type(exc).__name__}")
        except Exception as exc:  # defusedxml raises its own errors for XML attacks
            return CvText(None, f"DOCX refused: {type(exc).__name__}")
    else:
        raw = content.decode("utf-8", errors="replace")
    text, n = redact(_normalize(raw)[:MAX_CV_CHARS])
    return CvText(text, None, n)
