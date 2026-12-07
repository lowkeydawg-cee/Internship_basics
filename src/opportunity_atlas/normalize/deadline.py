"""Deterministic deadline normalization. Ambiguity becomes an explicit uncertainty."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from dateutil import parser as dateparser

_NUMERIC = re.compile(r"^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\s*$")
_ISO = re.compile(r"^\s*\d{4}-\d{2}-\d{2}\s*$")
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_ROLLING = re.compile(r"(?i)\b(rolling|open until filled|ongoing|asap)\b")


@dataclass(frozen=True)
class DeadlineResult:
    value: date | None
    uncertainty: str | None = None


def normalize_deadline(text: str | None) -> DeadlineResult:
    if not text or not text.strip():
        return DeadlineResult(None, "deadline not stated")
    raw = text.strip()
    if _ROLLING.search(raw):
        return DeadlineResult(None, f"rolling or open-ended deadline: {raw!r}")
    m = _NUMERIC.match(raw)
    if m and not _ISO.match(raw):
        a, b = int(m.group(1)), int(m.group(2))
        if a <= 12 and b <= 12 and a != b:
            return DeadlineResult(None, f"ambiguous day/month order: {raw!r}")
    if not _ISO.match(raw) and not _YEAR.search(raw):
        return DeadlineResult(None, f"deadline has no year, refusing to guess: {raw!r}")
    try:
        parsed = dateparser.parse(raw, fuzzy=True, dayfirst=bool(m and int(m.group(1)) > 12))
    except (ValueError, OverflowError):
        return DeadlineResult(None, f"unparseable deadline: {raw!r}")
    if parsed is None:
        return DeadlineResult(None, f"unparseable deadline: {raw!r}")
    return DeadlineResult(parsed.date())


def is_expired(deadline: date | None, today: date) -> bool:
    return deadline is not None and deadline < today
