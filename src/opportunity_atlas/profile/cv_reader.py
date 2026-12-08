"""Suggest profile facts from a CV's text. Suggestions only: nothing is saved until the
candidate confirms each one, and every suggestion quotes the CV line it came from.

Rule-based on purpose: it can miss facts, but it cannot invent one. Facts a CV rarely
states reliably (work authorization, sponsorship needs) are never suggested; the
candidate fills them in by hand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from opportunity_atlas.domain.profile import DegreeLevel

# Demonyms and country names -> ISO 3166-1 alpha-2, focused on the region plus common
# study destinations. Unknown names are left for the candidate to type.
COUNTRIES: dict[str, str] = {
    "rwanda": "RW",
    "rwandan": "RW",
    "kenya": "KE",
    "kenyan": "KE",
    "uganda": "UG",
    "ugandan": "UG",
    "tanzania": "TZ",
    "tanzanian": "TZ",
    "burundi": "BI",
    "burundian": "BI",
    "congolese": "CD",
    "drc": "CD",
    "democratic republic of the congo": "CD",
    "south sudan": "SS",
    "south sudanese": "SS",
    "ethiopia": "ET",
    "ethiopian": "ET",
    "nigeria": "NG",
    "nigerian": "NG",
    "ghana": "GH",
    "ghanaian": "GH",
    "south africa": "ZA",
    "south african": "ZA",
    "zambia": "ZM",
    "zambian": "ZM",
    "zimbabwe": "ZW",
    "zimbabwean": "ZW",
    "malawi": "MW",
    "malawian": "MW",
    "cameroon": "CM",
    "cameroonian": "CM",
    "senegal": "SN",
    "senegalese": "SN",
    "united kingdom": "GB",
    "british": "GB",
    "united states": "US",
    "american": "US",
    "canada": "CA",
    "canadian": "CA",
    "france": "FR",
    "french": "FR",
    "germany": "DE",
    "german": "DE",
    "belgium": "BE",
    "belgian": "BE",
    "india": "IN",
    "indian": "IN",
    "china": "CN",
    "chinese": "CN",
}
_COUNTRY_RE = "|".join(sorted((re.escape(k) for k in COUNTRIES), key=len, reverse=True))
_NATIONALITY = re.compile(
    rf"(?i)\b(?:nationality|citizenship|citizen of|national of)\s*[:\-]?\s*({_COUNTRY_RE})\b"
)

_DEGREES: list[tuple[DegreeLevel, re.Pattern[str]]] = [
    (DegreeLevel.PHD, re.compile(r"(?i)\b(ph\.?\s?d|doctor of philosophy|doctorate)\b")),
    (
        DegreeLevel.MASTER,
        re.compile(r"(?i)\b(master(?:'s|s)? (?:of|in|degree)|m\.?sc|m\.?a\.?\b|mba|m\.?eng)\b"),
    ),
    (
        DegreeLevel.BACHELOR,
        re.compile(
            r"(?i)\b(bachelor(?:'s|s)? (?:of|in|degree)|b\.?sc|b\.?eng|b\.?tech|b\.?a\.?\b|"
            r"undergraduate degree|licen[cs]e in)\b"
        ),
    ),
    (DegreeLevel.ASSOCIATE, re.compile(r"(?i)\b(advanced diploma|associate degree|a1 level)\b")),
    (DegreeLevel.HIGH_SCHOOL, re.compile(r"(?i)\b(high school|secondary school|a[- ]level)\b")),
]
_FIELD = re.compile(
    r"(?i)\b(?:in|of science in|of arts in|of engineering in)\s+"
    r"([A-Z][A-Za-z&,\- ]{2,60}?)(?=\s*(?:[,(|\u2013\u2014-]|\d|$))"
)
_YEAR = re.compile(r"\b(19[89]\d|20\d\d)\b")
_GRAD_CUE = re.compile(r"(?i)\b(expected|graduat\w*|class of|completion|to be completed)\b")
_SKILLS_HEAD = re.compile(r"(?i)^\s*(technical\s+)?skills?\b[^:]*[:\-]?\s*(.*)$")
_SECTION = re.compile(
    r"(?i)^\s*(education|experience|work experience|projects?|languages?|references?|"
    r"certifications?|awards?|publications?|interests|volunteer\w*|leadership)\s*:?\s*$"
)


@dataclass(frozen=True)
class Suggestion:
    field: str  # profile field name
    value: str  # value as it would be saved (ISO code, enum value, year, text)
    quote: str  # the CV text it came from
    line: int  # 1-based line number in the extracted text
    note: str = ""


def _clip(text: str) -> str:
    return text.strip()[:200]


def suggest_profile(text: str) -> list[Suggestion]:
    lines = text.splitlines()
    out: list[Suggestion] = []
    seen: set[tuple[str, str]] = set()

    def add(s: Suggestion) -> None:
        key = (s.field, s.value.lower())
        if key not in seen:
            seen.add(key)
            out.append(s)

    best_degree: tuple[int, Suggestion] | None = None
    order = [d for d, _ in _DEGREES]
    for n, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        m = _NATIONALITY.search(line)
        if m:
            add(Suggestion("citizenships", COUNTRIES[m.group(1).lower()], _clip(line), n))
        for level, pat in _DEGREES:
            if pat.search(line):
                rank = order.index(level)
                s = Suggestion(
                    "degree_level", level.value, _clip(line), n, "highest degree named in the CV"
                )
                if best_degree is None or rank < best_degree[0]:
                    best_degree = (rank, s)
                f = _FIELD.search(line)
                if f and level in (DegreeLevel.BACHELOR, DegreeLevel.MASTER, DegreeLevel.PHD):
                    add(Suggestion("fields_of_study", f.group(1).strip(" ,-"), _clip(line), n))
                years = [int(y) for y in _YEAR.findall(line)]
                if years:
                    window = " ".join(lines[n - 1 : n + 1])
                    if _GRAD_CUE.search(window) or len(years) >= 2:
                        add(
                            Suggestion(
                                "graduation_year",
                                str(max(years)),
                                _clip(line),
                                n,
                                f"latest year on the {level.value} line",
                            )
                        )
                break
        sk = _SKILLS_HEAD.match(line)
        if sk:
            block = [(n, sk.group(2))] if sk.group(2) else []
            for k, nxt in enumerate(lines[n : n + 8], start=n + 1):
                if not nxt.strip() or _SECTION.match(nxt):
                    break
                block.append((k, nxt))
            for k, chunk in block:
                for name in re.split(r"[,;|\u2022\u00b7]", chunk):
                    name = name.strip(" -*\t")
                    if 1 < len(name) <= 40 and not _YEAR.search(name):
                        add(Suggestion("skills", name, _clip(chunk), k, "listed under Skills"))
    if best_degree is not None:
        add(best_degree[1])
    # Only one graduation year can be saved: keep the one tied to the highest degree.
    grads = [s for s in out if s.field == "graduation_year"]
    if len(grads) > 1 and best_degree is not None:
        keep = [g for g in grads if g.line == best_degree[1].line] or grads[-1:]
        out = [s for s in out if s.field != "graduation_year"] + keep
    return out
