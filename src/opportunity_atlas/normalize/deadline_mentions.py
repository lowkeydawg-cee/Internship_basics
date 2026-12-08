"""Find application deadlines in the text of an official announcement (usually a PDF).

Deterministic and explainable: every deadline found keeps the label it was found under
and the exact text it came from. Rules:

* A date counts only when a deadline cue ("deadline", "not later than", "closing date",
  Kinyarwanda "itariki ntarengwa", "bitarenze", ...) is in the same table column or the
  same sentence. Dates under "study begins", "interview", "results" are ignored.
* Day/month order is never guessed: 05/06/2027 is reported as ambiguous and dropped.
* A date without a year is never completed.
* When an announcement states several different deadlines, the earliest is the one an
  applicant must meet, and all of them are reported.

The input is untrusted page text. Nothing in it is ever followed as an instruction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

_MONTHS = {
    # English
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
    "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    # French (Rwanda's third official language)
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "décembre": 12, "decembre": 12,
    # Kinyarwanda
    "mutarama": 1, "gashyantare": 2, "werurwe": 3, "mata": 4, "gicurasi": 5, "kamena": 6,
    "nyakanga": 7, "kanama": 8, "nzeri": 9, "ukwakira": 10, "ugushyingo": 11, "ukuboza": 12,
}  # fmt: skip
_MONTH_RE = "|".join(sorted((re.escape(m) for m in _MONTHS), key=len, reverse=True))

_DAY_MONTH_YEAR = re.compile(
    rf"(?i)\b(\d{{1,2}})(?:st|nd|rd|th|er)?\s+(?:of\s+)?({_MONTH_RE})\.?,?\s+(\d{{4}})\b"
)
_MONTH_DAY_YEAR = re.compile(
    rf"(?i)\b({_MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,\s*|\s+)(\d{{4}})\b"
)
# "from 1 to 21 October 2026": the window closes on the second day.
_DAY_RANGE = re.compile(
    rf"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:to|-|\u2013|until|till)\s*(\d{{1,2}})"
    rf"(?:st|nd|rd|th)?\s+({_MONTH_RE})\.?,?\s+(\d{{4}})\b"
)
_NUMERIC = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")

_CUE = re.compile(
    r"(?i)(deadline|closing date|closes? on|close[sd]?\b|not later than|no later than|"
    r"on or before|latest by|submitted by|submit\w*[^.]{0,60}\bby\b|apply by|"
    r"applications? (?:are )?(?:open )?until|application period|until|till|"
    r"date limite|au plus tard|"
    r"itariki ntarengwa|ntarengwa|bitarenze|kugeza ku [wy]a|mbere y[a']?)"
)
_NOT_A_DEADLINE = re.compile(
    r"(?i)(study begins|studies begin|start date|starts?|commenc|begin|intake starts|"
    r"interview|results?|publish|announce|dated?\b|issued|signed|orientation|arrival)"
)
_SEGMENT = re.compile(r"\S+(?: \S+)*")  # runs of text separated by 2+ spaces
_WS = re.compile(r"\s+")
MAX_LOOKAHEAD_LINES = 3


@dataclass(frozen=True)
class DeadlineMention:
    value: date
    raw: str  # the date exactly as written
    label: str  # the column header or sentence it was found under
    quote: str  # the text it came from, whitespace collapsed


@dataclass(frozen=True)
class DocumentDeadline:
    value: date | None
    raw: str | None
    quote: str | None
    mentions: tuple[DeadlineMention, ...] = ()
    notes: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class _Found:
    start: int
    end: int
    raw: str
    value: date | None
    note: str | None = None


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _dates_in(line: str) -> list[_Found]:
    found: list[_Found] = []
    taken: list[tuple[int, int]] = []

    def free(s: int, e: int) -> bool:
        return all(e <= a or s >= b for a, b in taken)

    for m in _DAY_RANGE.finditer(line):
        v = _mk(int(m.group(4)), _MONTHS[m.group(3).lower()], int(m.group(2)))
        found.append(_Found(m.start(), m.end(), m.group(0), v, None if v else "impossible date"))
        taken.append(m.span())
    for m in _DAY_MONTH_YEAR.finditer(line):
        if not free(*m.span()):
            continue
        v = _mk(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
        found.append(_Found(m.start(), m.end(), m.group(0), v, None if v else "impossible date"))
        taken.append(m.span())
    for m in _MONTH_DAY_YEAR.finditer(line):
        if free(*m.span()):
            v = _mk(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))
            found.append(
                _Found(m.start(), m.end(), m.group(0), v, None if v else "impossible date")
            )
            taken.append(m.span())
    for m in _ISO.finditer(line):
        if free(*m.span()):
            v = _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            found.append(
                _Found(m.start(), m.end(), m.group(0), v, None if v else "impossible date")
            )
            taken.append(m.span())
    for m in _NUMERIC.finditer(line):
        if not free(*m.span()):
            continue
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if a <= 12 and b <= 12 and a != b:
            found.append(_Found(m.start(), m.end(), m.group(0), None, "ambiguous day/month order"))
        else:
            # Rwanda writes dates day first; 25/08/2026 is unambiguous.
            v = _mk(y, b, a) if a > 12 or a == b else _mk(y, a, b)
            found.append(
                _Found(m.start(), m.end(), m.group(0), v, None if v else "impossible date")
            )
        taken.append(m.span())
    return sorted(found, key=lambda f: f.start)


def explicit_dates(text: str) -> list[tuple[str, date | None, str | None]]:
    """Every fully written date in ``text`` as (raw, value, problem). Public helper for
    the deadline normalizer; a range yields its closing day."""
    return [(f.raw, f.value, f.note) for f in _dates_in(_WS.sub(" ", text))]


def _segments(line: str) -> list[tuple[int, int, str]]:
    """Column cells of a layout line: text runs separated by two or more spaces."""
    return [(m.start(), m.end(), m.group(0)) for m in _SEGMENT.finditer(line)]


def _cell_for(span: tuple[int, int], cells: list[tuple[int, int, str]]) -> str | None:
    """The header cell above a value: the one overlapping it most, else the nearest."""
    best: tuple[float, str] | None = None
    for s, e, text in cells:
        overlap = min(e, span[1]) - max(s, span[0])
        dist = -overlap if overlap > 0 else abs((s + e) / 2 - (span[0] + span[1]) / 2) + 1000
        if best is None or dist < best[0]:
            best = (dist, text)
    return best[1] if best else None


def _is_deadline_label(label: str) -> bool:
    return bool(_CUE.search(label)) and not (
        _NOT_A_DEADLINE.search(label) and not re.search(r"(?i)deadline|ntarengwa", label)
    )


def _collapse(*parts: str) -> str:
    return _WS.sub(" ", " | ".join(p.strip() for p in parts if p.strip()))[:240]


def find_deadlines(text: str | None) -> DocumentDeadline:
    if not text or not text.strip():
        return DocumentDeadline(None, None, None, notes=("announcement text is empty",))
    lines = text.splitlines()
    mentions: list[DeadlineMention] = []
    notes: list[str] = []

    def keep(f: _Found, label: str, quote: str) -> None:
        if f.value is None:
            notes.append(f"{f.note}: {f.raw!r} under {label.strip()!r}")
            return
        mentions.append(DeadlineMention(f.value, f.raw, _WS.sub(" ", label).strip(), quote))

    for i, line in enumerate(lines):
        if not _CUE.search(_WS.sub(" ", line)):
            continue
        here = _dates_in(line)
        if here:
            # Each date is judged by the words between it and the previous date on the
            # line: "from 06/11/2026 until 14/11/2026" keeps only the second one, and
            # "Deadline: 1 May 2027   Start: 1 Sept 2027" only the first.
            prev_end = 0
            for f in here:
                context = _WS.sub(" ", line[prev_end : f.start])
                prev_end = f.end
                cues = list(_CUE.finditer(context))
                if not cues:
                    continue
                after_cue = context[cues[-1].end() :]
                if _NOT_A_DEADLINE.search(after_cue):
                    continue
                keep(f, context[-90:], _collapse(line))
            continue
        # A header row: the dates are in the next rows, under the same columns.
        header_cells = _segments(line)
        for j in range(i + 1, min(i + 1 + MAX_LOOKAHEAD_LINES, len(lines))):
            row = lines[j]
            if not row.strip():
                continue
            row_dates = _dates_in(row)
            if not row_dates:
                if _CUE.search(row):
                    break  # another header: stop here
                continue
            for f in row_dates:
                label = _cell_for((f.start, f.end), header_cells) or line
                if _is_deadline_label(label):
                    keep(f, label, _collapse(line, row))
            break

    seen: set[tuple[date, str]] = set()
    unique: list[DeadlineMention] = []
    for m in mentions:
        if (m.value, m.label) not in seen:
            seen.add((m.value, m.label))
            unique.append(m)
    if not unique:
        return DocumentDeadline(
            None, None, None, notes=tuple(notes) or ("no deadline stated in the announcement",)
        )
    earliest = min(unique, key=lambda m: m.value)
    distinct = sorted({m.value for m in unique})
    if len(distinct) > 1:
        listed = "; ".join(f"{m.label}: {m.value.isoformat()}" for m in unique)
        notes.append(f"announcement states {len(distinct)} different deadlines ({listed}); "
                     f"the earliest, {earliest.value.isoformat()}, is used")  # fmt: skip
    return DocumentDeadline(
        earliest.value, earliest.raw, earliest.quote, tuple(unique), tuple(notes)
    )
