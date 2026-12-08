"""Find the application deadline inside an official document's text.

Deterministic: a date counts only when it sits on a line that says "deadline" (or
"closing date", "on or before", ...) or directly under such a heading in a table. Every
result carries the quoted lines. Several different dates are reported, never merged:
the earliest is used and the record stays marked so a human checks it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from opportunity_atlas.normalize.deadline import normalize_deadline

_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
DATE = re.compile(
    rf"(?i)\b(\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS}\.?,?\s+\d{{4}}"
    rf"|{_MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
    r"|\d{4}-\d{2}-\d{2})\b"
)
_CUE = re.compile(
    r"(?i)\b(deadline|closing date|closes|close on|on or before|not later than|no later than|"
    r"submission date|last date|apply by|applications? (?:must|should) be (?:submitted|received))"
)


@dataclass(frozen=True)
class DocumentDeadline:
    value: str | None  # the date text to normalize, e.g. "20 October 2026"
    quote: str | None
    candidates: tuple[str, ...] = field(default_factory=tuple)
    note: str = ""


def find_document_deadline(text: str) -> DocumentDeadline:
    lines = [ln.strip() for ln in text.splitlines()]
    hits: list[tuple[str, str]] = []  # (date text, quote)
    for i, line in enumerate(lines):
        if not _CUE.search(line):
            continue
        same = [m.group(1) for m in DATE.finditer(line)]
        if same:
            hits.extend((d, line) for d in same)
            continue
        # Table layout: headings on one line, values on the next non-empty line. Every
        # date there is kept; if they differ, the earliest is used and the note says so.
        nxt = next((ln for ln in lines[i + 1 : i + 3] if ln), "")
        hits.extend((m.group(1), f"{line} / {nxt}") for m in DATE.finditer(nxt))
    seen: dict[str, tuple[str, str]] = {}
    for d, q in hits:
        parsed = normalize_deadline(d).value
        if parsed is not None:
            seen.setdefault(parsed.isoformat(), (d, q))
    if not seen:
        return DocumentDeadline(None, None, (), "no dated deadline found in the document")
    ordered = sorted(seen)
    first = seen[ordered[0]]
    note = (
        ""
        if len(ordered) == 1
        else (
            f"document states {len(ordered)} different deadline dates; earliest used: "
            + ", ".join(ordered)
        )
    )
    return DocumentDeadline(first[0], first[1][:300], tuple(ordered), note)
