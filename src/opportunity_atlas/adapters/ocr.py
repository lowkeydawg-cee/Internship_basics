"""Text recognition (OCR) for scanned official PDFs that have no text layer.

Optional: it runs only when the ``pdftoppm`` (poppler-utils) and ``tesseract`` programs
are installed (on Ubuntu: ``sudo apt install poppler-utils tesseract-ocr``). Pages are
rendered in a private temporary folder with fixed argument lists (no shell), a page cap
and a time limit. OCR text can contain reading mistakes, so everything read this way is
labelled "read by text recognition" for you to confirm on the PDF itself.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404 - fixed argument lists, no shell
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

MAX_OCR_PAGES = 4
TIMEOUT_SECONDS = 60
OCR_LANGS = "eng"  # add "+fra" when tesseract-ocr-fra is installed

Runner = Callable[[list[str]], subprocess.CompletedProcess[bytes]]


def _run(cmd: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603  # nosec B603
        cmd, capture_output=True, timeout=TIMEOUT_SECONDS, check=False
    )


@dataclass(frozen=True)
class OcrText:
    text: str | None
    error: str | None = None
    pages: int = 0


def ocr_available() -> bool:
    return bool(shutil.which("pdftoppm") and shutil.which("tesseract"))


def _langs(runner: Runner, tesseract: str) -> str:
    done = runner([tesseract, "--list-langs"])
    have = set(done.stdout.decode("utf-8", "replace").split())
    return "eng+fra" if {"eng", "fra"} <= have else OCR_LANGS


def ocr_pdf(content: bytes, runner: Runner = _run) -> OcrText:
    """Recognise the text of the first pages of a scanned PDF. Never raises."""
    pdftoppm, tesseract = shutil.which("pdftoppm"), shutil.which("tesseract")
    if not (pdftoppm and tesseract):
        return OcrText(None, "text recognition is not installed (poppler-utils, tesseract-ocr)")
    try:
        with tempfile.TemporaryDirectory(prefix="backtoit-ocr-") as tmp:
            pdf = Path(tmp) / "doc.pdf"
            pdf.write_bytes(content)
            done = runner(
                [
                    pdftoppm,
                    "-r",
                    "200",
                    "-gray",
                    "-png",
                    "-f",
                    "1",
                    "-l",
                    str(MAX_OCR_PAGES),
                    str(pdf),
                    str(Path(tmp) / "page"),
                ]
            )
            if done.returncode != 0:
                return OcrText(None, "the PDF pages could not be rendered for text recognition")
            langs = _langs(runner, tesseract)
            parts: list[str] = []
            pages = sorted(Path(tmp).glob("page*.png"))[:MAX_OCR_PAGES]
            for page in pages:
                out = runner([tesseract, str(page), "stdout", "-l", langs, "--psm", "4"])
                if out.returncode == 0:
                    parts.append(out.stdout.decode("utf-8", "replace"))
            text = "\n".join(parts).strip()
            if len(text) < 20:
                return OcrText(None, "text recognition found no readable text", len(pages))
            return OcrText(text, None, len(pages))
    except subprocess.TimeoutExpired:
        return OcrText(None, "text recognition took too long; not read")
    except OSError as exc:
        return OcrText(None, f"text recognition failed: {type(exc).__name__}")
