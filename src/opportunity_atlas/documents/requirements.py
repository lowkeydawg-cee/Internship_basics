"""What a call asks you to submit, read from its own words (no model).

Each requirement carries the sentence it came from, so the "What to send" pack can show
why an item is on the list. Recognises English, French and a few Kinyarwanda terms.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_I = re.IGNORECASE
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4}

# key, label, pattern. Order is the order shown.
CATALOG: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("cv", "CV", re.compile(r"\b(curriculum vitae|cv|résumé|resume)\b", _I)),
    (
        "letter",
        "Motivation or application letter",
        re.compile(
            r"\b(cover letter|motivation letter|letter of motivation|application letter"
            r"|statement of purpose|personal statement|lettre de motivation|ibaruwa isaba)\b",
            _I,
        ),
    ),
    ("essay", "Essay", re.compile(r"\bessays?\b", _I)),
    (
        "transcripts",
        "Academic transcripts",
        re.compile(r"\b(transcripts?|academic records?|relevés? de notes|results slip)\b", _I),
    ),
    (
        "certificates",
        "Degree or school certificates",
        re.compile(
            r"\b(degree certificates?|academic certificates?|diplomas?|a-level certificate"
            r"|advanced level certificate|certificate of (graduation|completion)|impamyabumenyi)\b",
            _I,
        ),
    ),
    (
        "recommendations",
        "Recommendation letters",
        re.compile(
            r"\b(recommendation letters?|letters? of recommendation|reference letters?"
            r"|letters? of reference|referees?|lettres? de recommandation)\b",
            _I,
        ),
    ),
    (
        "id",
        "National ID or passport",
        re.compile(
            r"\b(national id|id card|identity card|passport(?! ?-?size)(?! photo)(?:s)?"
            r"|bio-?data page|indangamuntu|carte d'identité)\b",
            _I,
        ),
    ),
    ("photo", "Passport-size photo", re.compile(r"\bpassport[- ]size(d)? photo", _I)),
    ("birth", "Birth certificate", re.compile(r"\bbirth certificate\b", _I)),
    (
        "language",
        "English test result",
        re.compile(r"\b(ielts|toefl|duolingo english|english proficiency)\b", _I),
    ),
    (
        "proposal",
        "Research proposal or study plan",
        re.compile(r"\b(research proposal|study plan|study/research plan|research plan)\b", _I),
    ),
    (
        "admission",
        "Admission or offer letter",
        re.compile(
            r"\b(admission letter|offer of admission|acceptance letter|conditional offer)\b", _I
        ),
    ),
    ("medical", "Medical certificate", re.compile(r"\bmedical (certificate|form|exam)", _I)),
    ("form", "Application form", re.compile(r"\b(application form|formulaire)\b", _I)),
    ("portfolio", "Portfolio or work samples", re.compile(r"\b(portfolio|writing sample)", _I)),
)
_COUNT = re.compile(
    r"\b(one|two|three|four|[1-4])\s+(?:\w+\s+){0,2}(recommendation|reference|referee)", _I
)
_WORDS = re.compile(
    r"\b(\d{3,4})[- ]words?\b|\b(?:maximum|max\.?|up to|not exceed)\D{0,12}(\d{3,4})\s*words", _I
)
_SENTENCE = re.compile(r"(?<=[.!?;•●])\s+|\n+")
_CUE = re.compile(
    r"(?i)\b(required documents|application requirements|documents? required|requirements"
    r"|how to apply|submit the following|must submit|should submit|applicants? must|attach"
    r"|dossier de candidature|pièces à fournir|ibisabwa)\b"
)


@dataclass(frozen=True)
class Requirement:
    key: str
    label: str
    quote: str
    count: int | None = None  # e.g. 2 recommendation letters
    word_limit: int | None = None


def find_requirements(text: str) -> list[Requirement]:
    """Requirements stated in ``text``; each with the sentence that states it."""
    sentences = [" ".join(s.split()) for s in _SENTENCE.split(text) if s.strip()]
    out: dict[str, Requirement] = {}
    for s in sentences:
        for key, label, pat in CATALOG:
            if key in out or not pat.search(s):
                continue
            count = None
            if key == "recommendations":
                m = _COUNT.search(s)
                count = _NUM.get(m.group(1).lower()) if m else None
            limit = None
            if key in ("letter", "essay", "proposal"):
                w = _WORDS.search(s)
                limit = int(w.group(1) or w.group(2)) if w else None
            out[key] = Requirement(key, label, s[:240], count, limit)
    return [out[k] for k, _, _ in CATALOG if k in out]


def requirements_section(text: str, limit: int = 2500) -> tuple[str, str] | None:
    """The part of an announcement that lists what to submit: (excerpt, first line).

    None when the text has no such cue, so nothing unrelated is stored.
    """
    m = _CUE.search(text)
    if not m:
        return None
    start = max(0, text.rfind("\n", 0, m.start()))
    excerpt = text[start : start + limit].strip()
    if not find_requirements(excerpt):
        return None
    first = next((ln.strip() for ln in excerpt.splitlines() if ln.strip()), excerpt[:120])
    return excerpt, first[:200]
