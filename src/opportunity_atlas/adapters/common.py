"""Helpers shared by deterministic adapters. Page text is untrusted data throughout."""

from __future__ import annotations

import re
import unicodedata

from bs4 import BeautifulSoup

from opportunity_atlas.domain.models import Claim, Evidence, OpportunityKind

_WS = re.compile(r"\s+")
_INLINE_WS = re.compile(r"[^\S\n]+")
_NEWLINES = re.compile(r"\s*\n\s*")
# Zero-width and bidirectional control characters (trojan-source style tricks).
_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
MAX_FIELD_CHARS = 4000


def clean_text(text: str, keep_lines: bool = False) -> str:
    """Normalize unicode, drop zero-width characters, collapse whitespace.

    With ``keep_lines`` single newlines survive, so block boundaries stay visible to
    label matching ("Location: X" on one line, "Deadline: Y" on the next).
    """
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH.sub("", text)
    if keep_lines:
        text = _NEWLINES.sub("\n", _INLINE_WS.sub(" ", text))
        return text.strip()[:MAX_FIELD_CHARS]
    return _WS.sub(" ", text).strip()[:MAX_FIELD_CHARS]


def html_to_text(fragment: str) -> str:
    soup = BeautifulSoup(fragment, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    return clean_text(soup.get_text("\n"), keep_lines=True)


_LABELS: dict[str, tuple[str, ...]] = {
    "deadline": ("application deadline", "deadline", "apply by", "closing date", "closes on"),
    "location": ("location", "based in"),
}


# "Applications ran 23 Jul to 25 Aug 2026", "Applications open until 12 Oct 2026":
# the closing date is the last date in the phrase.
_APPLICATION_WINDOW = re.compile(
    r"(?i)\bapplications?\s+(?:ran|run|runs|are open|open|opened|close|closes|closed)\b"
    r"[^.;\n]{0,40}?\b(?:until|till|to|on|by)\s+(\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{4})"
)


def find_labeled(text: str, field: str) -> tuple[str, str] | None:
    """Find ``Label: value`` in ``text``. Returns (value, quote) or None."""
    if field == "deadline":
        w = _APPLICATION_WINDOW.search(text)
        if w:
            return w.group(1).strip(), clean_text(w.group(0))
    labels = "|".join(re.escape(lbl) for lbl in _LABELS[field])
    m = re.search(rf"(?i)\b({labels})\s*[:\-\u2013]\s*([^.;|\n]{{2,60}}(?:\.\s?\d{{4}})?)", text)
    if not m:
        return None
    value = m.group(2).strip().rstrip(",")
    return value, clean_text(m.group(0))


def claim(
    source_url: str, value: str | None, *, quote: str | None = None, selector: str | None = None
) -> Claim:
    """Build a claim; a value with neither quote nor selector becomes missing evidence."""
    if value is None or not (quote or selector):
        return Claim(value=None, evidence=Evidence.absent(source_url))
    return Claim(
        value=clean_text(value),
        evidence=Evidence.model_validate(
            {"source_url": source_url, "quote": quote, "selector": selector}
        ),
    )


def guess_kind(*texts: str) -> OpportunityKind:
    joined = " ".join(texts).lower()
    if "scholarship" in joined or "fellowship" in joined or "bursary" in joined:
        return OpportunityKind.SCHOLARSHIP
    if "intern" in joined or "placement" in joined or "co-op" in joined:
        return OpportunityKind.INTERNSHIP
    return OpportunityKind.UNKNOWN
