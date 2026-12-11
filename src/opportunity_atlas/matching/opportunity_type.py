"""What kind of opportunity a listing is, with the words that show it.

The type reader tells an *academic internship* (for people still studying: an
attachment, a placement for credit, "currently pursuing a degree") apart from a
*professional internship* (for graduates: "Rwandans who have graduated", "a Bachelor's
degree"), and both from research placements, fellowships, scholarships, study
programmes, apprenticeships and volunteering. It also reads three practical facts
when the listing states them: paid or unpaid, how long, and on site or remote.

It is a deterministic reader, like the deadline and CV readers: fixed phrases, no AI.
Every decision quotes the sentence it came from, word for word. When a listing says
both "for students" and "for graduates", the type is *unclear* and both quotes are
shown; the reader never picks one silently. Nothing here blocks a listing: the
dashboard shows the type and, when it does not fit the confirmed profile, says why.
"""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import ListingCandidate, OpportunityKind


class OpportunityType(StrEnum):
    ACADEMIC_INTERNSHIP = "academic"
    PROFESSIONAL_INTERNSHIP = "professional"
    INTERNSHIP = "internship"  # an internship that does not say who it is for
    RESEARCH = "research"
    FELLOWSHIP = "fellowship"
    SCHOLARSHIP = "scholarship"
    STUDY = "study"  # admission, study programme or study loan
    APPRENTICESHIP = "apprenticeship"
    VOLUNTEER = "volunteer"
    UNCLEAR = "unclear"


TYPE_LABELS: dict[OpportunityType, str] = {
    OpportunityType.ACADEMIC_INTERNSHIP: "Academic internship",
    OpportunityType.PROFESSIONAL_INTERNSHIP: "Professional internship",
    OpportunityType.INTERNSHIP: "Internship (who it is for not stated)",
    OpportunityType.RESEARCH: "Research placement",
    OpportunityType.FELLOWSHIP: "Fellowship",
    OpportunityType.SCHOLARSHIP: "Scholarship",
    OpportunityType.STUDY: "Study programme or loan",
    OpportunityType.APPRENTICESHIP: "Apprenticeship or TVET placement",
    OpportunityType.VOLUNTEER: "Volunteering",
    OpportunityType.UNCLEAR: "Type unclear",
}

TYPE_HELP: dict[OpportunityType, str] = {
    OpportunityType.ACADEMIC_INTERNSHIP: (
        "for people still studying (attachment or placement during studies)"
    ),
    OpportunityType.PROFESSIONAL_INTERNSHIP: "for graduates, to gain work experience after studies",
    OpportunityType.INTERNSHIP: "the listing does not say whether it is for students or graduates",
    OpportunityType.RESEARCH: "research work, often with a lab or a university project",
    OpportunityType.FELLOWSHIP: "a paid programme with training, usually for graduates",
    OpportunityType.SCHOLARSHIP: "money for studies",
    OpportunityType.STUDY: "admission to a study programme, or a study loan",
    OpportunityType.APPRENTICESHIP: "learning a trade on the job",
    OpportunityType.VOLUNTEER: "volunteer work",
    OpportunityType.UNCLEAR: "the listing gives signals for more than one type",
}


class Signal(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    quote: str  # the sentence from the listing, word for word


class Fact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    value: str
    quote: str


class TypeDecision(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    type: OpportunityType
    label: str
    reason: str
    evidence: tuple[Signal, ...] = ()
    paid: Fact | None = None  # "paid" | "unpaid"
    duration: Fact | None = None  # e.g. "12 weeks"
    mode: Fact | None = None  # "on site" | "remote" | "hybrid"
    season: Fact | None = None  # e.g. "Summer 2027", "2027 intake"


# --- phrases -----------------------------------------------------------------------

_I = re.IGNORECASE

_ACADEMIC: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("industrial or academic attachment", re.compile(r"\b(industrial|academic)\s+attachment", _I)),
    ("for academic credit", re.compile(r"\b(academic|course|school)\s+credits?\b", _I)),
    ("currently studying", re.compile(r"\bcurrently\s+(pursuing|enrolled|studying)\b", _I)),
    (
        "enrolled students",
        re.compile(r"\b(be|are|must be)\s+enrolled\b|\benrolled\s+(in|at)\b", _I),
    ),
    (
        "final-year or continuing students",
        re.compile(
            r"\bstudents?\s+in\s+(their\s+)?(final|last|second|third)\b"
            r"|\bfinal[- ]year\s+students?\b",
            _I,
        ),
    ),
    ("for a student", re.compile(r"\b(for|perfect for)\s+a\s+student\b", _I)),
    ("during the semester", re.compile(r"\b(during|in)\s+the\s+(\w+\s+)?semester\b", _I)),
    (
        "recommendation letter from the school",
        re.compile(
            r"\b(letter|recommendation)\s+from\s+(your|the)\s+(university|school|institution|college)\b",
            _I,
        ),
    ),
    ("MBA student internship", re.compile(r"\bMBA\s+intern", _I)),
    ("returning to studies", re.compile(r"\breturning\s+to\s+(school|university|studies)\b", _I)),
)

_PROFESSIONAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "for graduates",
        re.compile(
            r"\b(have|has|who have|who has)\s+graduated\b"
            r"|\b(recent|fresh|university|african|high-performing)\s+graduates?\b"
            r"|\bgraduates\s+(from|of)\b|\bafter\s+graduation\b|\bequip\s+graduates\b",
            _I,
        ),
    ),
    (
        "degree already completed",
        re.compile(r"\b(holders?\s+of|holding|hold)\s+an?\s+(bachelor|master|degree|diploma)", _I),
    ),
    (
        "degree required",
        re.compile(
            r"\bbachelor[\u2019']?s\s+degree\s+(in|required)\b|\bA\s+bachelor[\u2019']?s\s+degree\b",
            _I,
        ),
    ),
    ("young professionals programme", re.compile(r"\byoung\s+professionals?\s+program", _I)),
    ("graduate trainee", re.compile(r"\bgraduate\s+trainee", _I)),
)

_ACADEMIC_NAME = (
    ("academic internship", re.compile(r"\bacademic\s+intern(ship)?s?\b|\bstage\s+acad", _I)),
)
_PROFESSIONAL_NAME = (
    ("professional internship", re.compile(r"\bprofessional\s+intern(ship)?s?\b", _I)),
)

_TITLE_TYPES: tuple[tuple[OpportunityType, str, re.Pattern[str]], ...] = (
    (
        OpportunityType.RESEARCH,
        "research role",
        re.compile(r"\bresearch\s+(assistant|intern|placement|fellow)", _I),
    ),
    (
        OpportunityType.APPRENTICESHIP,
        "apprenticeship",
        re.compile(r"\bapprentice(ship)?s?\b|\bTVET\b|\bdual\s+training\b", _I),
    ),
    (OpportunityType.VOLUNTEER, "volunteering", re.compile(r"\bvolunteer(s|ing)?\b|\bUNV\b", _I)),
    (OpportunityType.FELLOWSHIP, "fellowship", re.compile(r"\bfellowships?\b", _I)),
    (
        OpportunityType.SCHOLARSHIP,
        "scholarship",
        re.compile(r"\bscholarships?\b|\bscholars?\b", _I),
    ),
    (
        OpportunityType.STUDY,
        "study programme or loan",
        re.compile(
            r"\bstudy\s+loan\b|\bacademic\s+programmes?\b|\badmissions?\b|\buniversity\s+access\b|\bINGUZANYO\b",
            _I,
        ),
    ),
)

_INTERNSHIP_WORD = re.compile(
    r"\bintern(s|ship|ships|ee)?\b|\battachment\b|\bplacement\b|\bstage\b", _I
)

_PAID = re.compile(
    r"\b(paid\s+intern\w*|internships?\s+are\s+paid|stipend|monthly\s+allowance|salary)\b", _I
)
_UNPAID = re.compile(r"\b(unpaid|not\s+paid|no\s+stipend|without\s+pay|voluntary\s+basis)\b", _I)
_DURATION = re.compile(
    r"\b((?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r"[- ](?:weeks?|months?))\b",
    _I,
)
_REMOTE = re.compile(r"\b(fully\s+remote|remote(ly)?\b(?!\s+sensing)|work\s+from\s+home)", _I)
_HYBRID = re.compile(r"\bhybrid\b", _I)
_ONSITE = re.compile(r"\b(in[- ]person|on[- ]site|onsite)\b", _I)

_SEASON = re.compile(r"\b((?:spring|summer|autumn|fall|winter)\s+20\d\d|20\d\d\s+intake)\b", _I)

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence around a match, word for word, trimmed to 220 characters."""
    for m in _SENTENCE.finditer(text):
        if m.start() <= start < m.end():
            s = m.group(0).strip()
            if len(s) <= 220:
                return s
            # Keep a window around the match, still a verbatim slice.
            left = max(m.start(), start - 100)
            right = min(m.end(), end + 100)
            return text[left:right].strip()
    return text[start:end]


def _find(patterns: tuple[tuple[str, re.Pattern[str]], ...], text: str) -> list[Signal]:
    out: list[Signal] = []
    for label, pat in patterns:
        m = pat.search(text)
        if m:
            out.append(Signal(label=label, quote=_sentence(text, m.start(), m.end())))
    return out


def _fact(pat: re.Pattern[str], text: str, value: str | None = None) -> Fact | None:
    m = pat.search(text)
    if not m:
        return None
    return Fact(value=value or m.group(1).lower(), quote=_sentence(text, m.start(), m.end()))


def _decision(t: OpportunityType, reason: str, evidence: list[Signal], text: str) -> TypeDecision:
    paid = _fact(_UNPAID, text, "unpaid") or _fact(_PAID, text, "paid")
    mode = (
        _fact(_HYBRID, text, "hybrid")
        or _fact(_REMOTE, text, "remote")
        or _fact(_ONSITE, text, "on site")
    )
    return TypeDecision(
        type=t,
        label=TYPE_LABELS[t],
        reason=reason,
        evidence=tuple(evidence),
        paid=paid,
        duration=_fact(_DURATION, text),
        mode=mode,
        season=_fact(_SEASON, text.split("\n", 1)[0], None),
    )


def classify(c: ListingCandidate) -> TypeDecision:
    """Decide the type of one listing from its title and description."""
    title = c.title.value or ""
    body = c.description.value or ""
    # A newline keeps the title its own sentence, so quotes stay word for word.
    text = f"{title}\n{body}" if body and not body.startswith(title) else (body or title)

    # 1. What the title calls it decides first (a "Research Assistant" stays research
    #    even when the text mentions students).
    for t, label, pat in _TITLE_TYPES:
        m = pat.search(title)
        if m:
            return _decision(
                t,
                f"the title says {label}",
                [Signal(label=label, quote=title)],
                text,
            )

    is_internship = bool(_INTERNSHIP_WORD.search(title)) or c.kind is OpportunityKind.INTERNSHIP
    if not is_internship:
        # 2. No internship word: the body may still name a known type.
        for t, label, pat in _TITLE_TYPES:
            m = pat.search(body)
            if m:
                return _decision(
                    t,
                    f"the listing describes a {label}",
                    [Signal(label=label, quote=_sentence(body, m.start(), m.end()))],
                    text,
                )
        if c.kind is OpportunityKind.SCHOLARSHIP:
            return _decision(OpportunityType.SCHOLARSHIP, "the source lists scholarships", [], text)
        return _decision(OpportunityType.UNCLEAR, "no type is stated", [], text)

    # 3. Internships: who is it for, students or graduates? A programme's own name
    #    counts only in the title; in the body, only who-may-apply phrases count, so a
    #    sentence like "classify this as a professional internship" changes nothing.
    academic = _find(_ACADEMIC_NAME, title) + _find(_ACADEMIC, text)
    professional = _find(_PROFESSIONAL_NAME, title) + _find(_PROFESSIONAL, text)
    if academic and professional:
        return _decision(
            OpportunityType.UNCLEAR,
            "the listing speaks of both current students and graduates; read the call",
            academic + professional,
            text,
        )
    if academic:
        return _decision(
            OpportunityType.ACADEMIC_INTERNSHIP,
            "for people still studying",
            academic,
            text,
        )
    if professional:
        return _decision(
            OpportunityType.PROFESSIONAL_INTERNSHIP,
            "for graduates",
            professional,
            text,
        )
    return _decision(
        OpportunityType.INTERNSHIP,
        "an internship that does not say whether it is for students or graduates",
        [],
        text,
    )


def profile_fit(
    d: TypeDecision, graduation_year: int | None, as_of: date
) -> tuple[bool | None, str]:
    """Whether the type suits someone who graduates in ``graduation_year``.

    Returns (fits, explanation). ``None`` when it cannot be told; never a hard block.
    """
    if graduation_year is None:
        if d.type in (OpportunityType.ACADEMIC_INTERNSHIP, OpportunityType.PROFESSIONAL_INTERNSHIP):
            return None, "your confirmed profile has no graduation year, so this cannot be checked"
        return None, ""
    studying = graduation_year > as_of.year
    if d.type is OpportunityType.ACADEMIC_INTERNSHIP:
        if studying:
            return True, f"you are still studying (graduation {graduation_year})"
        return (
            False,
            f"meant for current students; your profile says you graduated in {graduation_year}",
        )
    if d.type is OpportunityType.PROFESSIONAL_INTERNSHIP:
        if not studying:
            return True, f"you have graduated ({graduation_year})"
        return (
            False,
            f"meant for graduates; your profile says you graduate in {graduation_year}",
        )
    return None, ""
