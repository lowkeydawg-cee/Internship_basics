"""Read a CV into SUGGESTED profile facts, each with the CV line it came from.

Deterministic, no AI model: every suggestion is a pattern match you can check against
the quoted line. Nothing becomes part of the profile until the candidate confirms it on
the dashboard (the profile rule: BackToIt never fills a field in by itself).

Things that are deliberately NOT inferred:
* citizenship from an address or a university's location (Kigali != Rwandan);
* a graduation year from a date that is not on a degree line;
* a skill from a word inside another word ("R" in "Rwanda").
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.profile import DegreeLevel
from opportunity_atlas.policy.scam import INJECTION_PATTERNS

READER_VERSION = "cv-reader-v1"


class Confidence(StrEnum):
    STATED = "stated"  # the CV says it in so many words
    LIKELY = "likely"  # a strong pattern, worth a quick check
    NOT_FOUND = "not_found"


class CvFact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    field: str
    value: str | None
    confidence: Confidence
    quote: str | None
    reason: str


class CvReading(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = READER_VERSION
    facts: tuple[CvFact, ...]
    warnings: tuple[str, ...] = ()
    lines_read: int = 0


# Highest level first: a CV listing "Advanced Level" and "Bachelor" is a bachelor.
_DEGREES: list[tuple[DegreeLevel, re.Pattern[str]]] = [
    (DegreeLevel.PHD, re.compile(r"(?i)\b(ph\.?\s?d|doctorate|doctor of philosophy)\b")),
    (
        DegreeLevel.MASTER,
        re.compile(r"(?i)\b(master'?s?|m\.?\s?sc|m\.?\s?a\b|mba|m\.?\s?eng|mph|llm)\b"),
    ),
    (
        DegreeLevel.BACHELOR,
        re.compile(
            r"(?i)\b(bachelor'?s?|b\.?\s?sc|b\.?\s?a\b|b\.?\s?eng|b\.?\s?tech|bba|llb|"
            r"licen[cs]e|undergraduate|a0)\b"
        ),
    ),
    (
        DegreeLevel.ASSOCIATE,
        re.compile(r"(?i)\b(advanced diploma|associate degree|higher diploma|a1)\b"),
    ),
    (
        DegreeLevel.HIGH_SCHOOL,
        re.compile(
            r"(?i)\b(advanced level|a[- ]level|senior six|s6|high school|secondary school|"
            r"tvet certificate|ordinary level)\b"
        ),
    ),
]
_WORDS = r"[A-Z][A-Za-z&-]+(?:\s+(?:[A-Z][A-Za-z&-]+|and|&|of))*"
# "Bachelor of Science in Computer Science, ..." -> "Computer Science" ("in" wins over
# "of", and a comma ends the field).
_FIELD_IN = re.compile(rf"\bin\s+({_WORDS})")
_FIELD_OF = re.compile(rf"(?i:\bof)\s+({_WORDS})")
_FIELD_EN = re.compile(rf"\ben\s+({_WORDS})")  # French: "Licence en Economie"
_FIELD_ABBR = re.compile(  # "BSc Electrical Engineering", "MSc. Data Science"
    rf"\b(?:B\.?\s?Sc|M\.?\s?Sc|B\.?\s?Eng|M\.?\s?Eng|B\.?\s?A|M\.?\s?A|B\.?\s?Tech|MBA|"
    rf"Ph\.?\s?D)\.?\s+({_WORDS})"
)
_NOT_A_FIELD = re.compile(r"(?i)^(science|arts|the|university|college|rwanda|kigali)$")
_YEAR = re.compile(r"\b(19[89]\d|20\d\d)\b")
_EXPECTED = re.compile(
    r"(?i)\b(expected|anticipated|graduat\w*|class of|until|to)\b\D{0,15}((?:19|20)\d\d)"
)
_PRESENT = re.compile(r"(?i)\b(present|current|ongoing|now|to date)\b")
_NATIONALITY = re.compile(
    r"(?i)\b(nationality|citizenship|citizen of|national of)\s*[:\-]?\s*([A-Za-z ]{3,30})"
)
_DEMONYM_CITIZEN = re.compile(r"(?i)\b([A-Z][a-z]+)\s+(?:citizen|national)\b")
DEMONYMS: dict[str, str] = {
    "rwandan": "RW", "rwanda": "RW", "kenyan": "KE", "kenya": "KE", "ugandan": "UG",
    "uganda": "UG", "tanzanian": "TZ", "tanzania": "TZ", "burundian": "BI", "burundi": "BI",
    "congolese": "CD", "drc": "CD", "nigerian": "NG", "nigeria": "NG", "ghanaian": "GH",
    "ghana": "GH", "ethiopian": "ET", "ethiopia": "ET", "south african": "ZA",
    "american": "US", "british": "GB", "canadian": "CA", "indian": "IN", "egyptian": "EG",
}  # fmt: skip
SKILLS: tuple[str, ...] = (
    "Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "PHP", "SQL", "R",
    "MATLAB", "Excel", "Power BI", "Tableau", "Data analysis", "Statistics",
    "Machine learning", "Deep learning", "Networking", "Cisco", "Linux", "Cybersecurity",
    "Cloud", "AWS", "Docker", "Git", "HTML", "CSS", "React", "Django", "Flask",
    "AutoCAD", "SolidWorks", "GIS", "Electrical installation", "Solar", "Renewable energy",
    "Mechatronics", "Embedded systems", "Arduino", "Accounting", "Finance", "Marketing",
    "Project management", "Research", "Public health", "Nursing", "Agriculture",
    "Teaching", "Communication", "Leadership", "Customer service", "Graphic design",
)  # fmt: skip
LANGUAGES = ("English", "French", "Kinyarwanda", "Swahili", "Kiswahili", "Arabic", "Chinese")
_SECTION = re.compile(r"(?i)^\s*(education|academic|qualifications?)\b")


def _skill_re(skill: str) -> re.Pattern[str]:
    # Whole words only; a one-letter skill must stand alone between separators.
    if len(skill) == 1:
        return re.compile(rf"(?:^|[\s,;/(]){re.escape(skill)}(?:$|[\s,;/)])")
    return re.compile(rf"(?i)(?<![\w+#]){re.escape(skill)}(?![\w+#])")


def _short(line: str) -> str:
    return line.strip()[:160]


def _degree(lines: list[str]) -> tuple[CvFact, str | None]:
    for level, pattern in _DEGREES:
        for line in lines:
            if pattern.search(line):
                return (
                    CvFact(
                        field="degree_level",
                        value=level.value,
                        confidence=Confidence.STATED,
                        quote=_short(line),
                        reason=f"highest qualification named on the CV ({level.value})",
                    ),
                    line,
                )
    return (
        CvFact(
            field="degree_level",
            value=None,
            confidence=Confidence.NOT_FOUND,
            quote=None,
            reason="no degree or school level found",
        ),
        None,
    )


def _field_of_study(degree_line: str | None) -> CvFact:
    if degree_line:
        for rx in (_FIELD_IN, _FIELD_EN, _FIELD_ABBR, _FIELD_OF):
            for m in rx.finditer(degree_line):
                value = re.sub(r"\s+(?:and|&|of)$", "", m.group(1).strip())
                if value and not _NOT_A_FIELD.match(value):
                    return CvFact(
                        field="fields_of_study",
                        value=value,
                        confidence=Confidence.LIKELY,
                        quote=_short(degree_line),
                        reason="the words after 'in' (or 'of') on the degree line",
                    )
    return CvFact(
        field="fields_of_study",
        value=None,
        confidence=Confidence.NOT_FOUND,
        quote=None,
        reason="no field of study found on a degree line",
    )


def _graduation_year(lines: list[str], degree_line: str | None, today: date) -> CvFact:
    if degree_line:
        i = lines.index(degree_line)
        window = lines[i : i + 3]  # the degree line and the two lines under it
        for line in window:
            m = _EXPECTED.search(line)
            if m and int(m.group(2)) <= today.year + 8:
                return CvFact(
                    field="graduation_year",
                    value=m.group(2),
                    confidence=Confidence.STATED,
                    quote=_short(line),
                    reason=f"'{m.group(1)}' followed by a year near the degree",
                )
        for line in window:
            years = [int(y) for y in _YEAR.findall(line) if int(y) <= today.year + 8]
            if years and not _PRESENT.search(line):
                return CvFact(
                    field="graduation_year",
                    value=str(max(years)),
                    confidence=Confidence.LIKELY,
                    quote=_short(line),
                    reason="the latest year next to the degree (end of the study period)",
                )
            if years and _PRESENT.search(line):
                return CvFact(
                    field="graduation_year",
                    value=None,
                    confidence=Confidence.NOT_FOUND,
                    quote=_short(line),
                    reason="study is ongoing and no expected graduation year is written; "
                    "add it yourself",
                )
    return CvFact(
        field="graduation_year",
        value=None,
        confidence=Confidence.NOT_FOUND,
        quote=None,
        reason="no year found on or under the degree line",
    )


def _citizenship(lines: list[str]) -> CvFact:
    for line in lines:
        m = _NATIONALITY.search(line)
        if m:
            words = m.group(2).strip().lower()
            code = next((c for k, c in DEMONYMS.items() if re.match(rf"{k}\b", words)), None)
            if code:
                return CvFact(
                    field="citizenships",
                    value=code,
                    confidence=Confidence.STATED,
                    quote=_short(line),
                    reason=f"'{m.group(1)}' is stated on the CV",
                )
        m2 = _DEMONYM_CITIZEN.search(line)
        if m2 and m2.group(1).lower() in DEMONYMS:
            return CvFact(
                field="citizenships",
                value=DEMONYMS[m2.group(1).lower()],
                confidence=Confidence.STATED,
                quote=_short(line),
                reason=f"'{m2.group(0)}' is stated on the CV",
            )
    return CvFact(
        field="citizenships",
        value=None,
        confidence=Confidence.NOT_FOUND,
        quote=None,
        reason="no nationality stated; an address or school location is not used as "
        "citizenship. Add it yourself if you want citizenship rules checked",
    )


def read_cv(text: str, today: date | None = None) -> CvReading:
    today = today or datetime.now(UTC).date()
    lines = [ln for ln in text.splitlines() if ln.strip()]
    warnings: list[str] = []
    for p in INJECTION_PATTERNS:
        m = p.search(text)
        if m:
            warnings.append(
                f"The CV contains text aimed at an AI system (“{m.group(0)[:60]}”). "
                "It was read as plain text and has no effect on matching."
            )
            break

    edu_start = next((i for i, ln in enumerate(lines) if _SECTION.match(ln)), None)
    degree_lines = lines[edu_start:] if edu_start is not None else lines
    degree, degree_line = _degree(degree_lines)
    facts = [
        degree,
        _field_of_study(degree_line),
        _graduation_year(lines, degree_line, today),
        _citizenship(lines),
    ]

    seen: set[str] = set()
    for skill in SKILLS:
        rx = _skill_re(skill)
        for line in lines:
            if rx.search(line) and skill.lower() not in seen:
                seen.add(skill.lower())
                facts.append(
                    CvFact(
                        field="skill",
                        value=skill,
                        confidence=Confidence.STATED,
                        quote=_short(line),
                        reason="named on the CV",
                    )
                )
                break
    for lang in LANGUAGES:
        rx = _skill_re(lang)
        hit = next((ln for ln in lines if rx.search(ln)), None)
        if hit:
            facts.append(
                CvFact(
                    field="language",
                    value=lang,
                    confidence=Confidence.STATED,
                    quote=_short(hit),
                    reason="named on the CV",
                )
            )
    if not lines:
        warnings.append("No text was found in the CV.")
    return CvReading(facts=tuple(facts), warnings=tuple(warnings), lines_read=len(lines))
