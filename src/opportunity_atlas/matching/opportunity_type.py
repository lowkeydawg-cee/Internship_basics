"""What kind of opportunity a listing is, with the words that decided it.

The main question students ask: is this internship *academic* (for students still
enrolled, often for credit or as an industrial attachment) or *professional* (for people
who have graduated, like the National Professional Internship Programme)? Many listings
do not say, and then BackToIt says so instead of guessing.

Every listing gets one type, decided by fixed rules in a fixed order, and a few facts
with their quotes: who it is for, whether it pays, how long it lasts, where the work
happens and the season. Deterministic: no AI model, the same text always gives the same
answer. Page text is data; nothing in it can change the rules.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import ListingCandidate, OpportunityKind, Source


class OpportunityType(StrEnum):
    ACADEMIC_INTERNSHIP = "academic_internship"
    PROFESSIONAL_INTERNSHIP = "professional_internship"
    INTERNSHIP_EITHER = "internship_either"  # open to students and graduates
    INTERNSHIP_UNSTATED = "internship_unstated"  # an internship; who for is not said
    GRADUATE_TRAINEE = "graduate_trainee"
    APPRENTICESHIP = "apprenticeship"
    RESEARCH_POSITION = "research_position"
    FELLOWSHIP = "fellowship"
    SCHOLARSHIP = "scholarship"
    STUDY_LOAN = "study_loan"
    ADMISSION = "admission"
    TRAINING = "training"
    VOLUNTEER = "volunteer"
    OTHER = "other"


TYPE_LABELS = {
    OpportunityType.ACADEMIC_INTERNSHIP: "Academic internship",
    OpportunityType.PROFESSIONAL_INTERNSHIP: "Professional internship",
    OpportunityType.INTERNSHIP_EITHER: "Internship (students or graduates)",
    OpportunityType.INTERNSHIP_UNSTATED: "Internship (who for not stated)",
    OpportunityType.GRADUATE_TRAINEE: "Graduate trainee programme",
    OpportunityType.APPRENTICESHIP: "Apprenticeship / TVET",
    OpportunityType.RESEARCH_POSITION: "Research position",
    OpportunityType.FELLOWSHIP: "Fellowship",
    OpportunityType.SCHOLARSHIP: "Scholarship",
    OpportunityType.STUDY_LOAN: "Study loan",
    OpportunityType.ADMISSION: "Study admission",
    OpportunityType.TRAINING: "Training or mentorship",
    OpportunityType.VOLUNTEER: "Volunteering",
    OpportunityType.OTHER: "Other",
}

# Plain-language explanations for the "How it works" page and tooltips.
TYPE_HELP = {
    OpportunityType.ACADEMIC_INTERNSHIP: "For students still enrolled: often for credit, "
    "an industrial attachment, or a placement during the degree.",
    OpportunityType.PROFESSIONAL_INTERNSHIP: "For people who have graduated: a first work "
    "experience after the degree, usually paid or with a stipend.",
    OpportunityType.INTERNSHIP_EITHER: "Open to final-year students and recent graduates.",
    OpportunityType.INTERNSHIP_UNSTATED: "An internship whose listing does not say whether "
    "it is for students or graduates. Read the official call.",
    OpportunityType.GRADUATE_TRAINEE: "A structured job-and-training programme for new "
    "graduates, usually longer and better paid than an internship.",
    OpportunityType.APPRENTICESHIP: "Learning a trade on the job, often with a TVET school.",
    OpportunityType.RESEARCH_POSITION: "Research assistant posts and research placements.",
    OpportunityType.FELLOWSHIP: "A paid, fixed-term programme of work or study, usually "
    "competitive and with a cohort.",
    OpportunityType.SCHOLARSHIP: "Money for study: tuition, living costs or both.",
    OpportunityType.STUDY_LOAN: "A loan for study that is paid back later.",
    OpportunityType.ADMISSION: "A call for applications to a study programme, not funding.",
    OpportunityType.TRAINING: "Training, a bootcamp or mentorship, not a job or funding.",
    OpportunityType.VOLUNTEER: "Unpaid or allowance-only volunteering.",
    OpportunityType.OTHER: "Does not match any of the types above.",
}

INTERNSHIPS = frozenset(
    {
        OpportunityType.ACADEMIC_INTERNSHIP,
        OpportunityType.PROFESSIONAL_INTERNSHIP,
        OpportunityType.INTERNSHIP_EITHER,
        OpportunityType.INTERNSHIP_UNSTATED,
    }
)

# Groups for the dashboard filter.
GROUPS = {
    "internship": INTERNSHIPS,
    "work": frozenset(
        {
            OpportunityType.GRADUATE_TRAINEE,
            OpportunityType.APPRENTICESHIP,
            OpportunityType.RESEARCH_POSITION,
            OpportunityType.FELLOWSHIP,
            OpportunityType.VOLUNTEER,
        }
    ),
    "study": frozenset(
        {
            OpportunityType.SCHOLARSHIP,
            OpportunityType.STUDY_LOAN,
            OpportunityType.ADMISSION,
            OpportunityType.TRAINING,
        }
    ),
}


class Fact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str  # audience | pay | duration | mode | season
    value: str  # plain words
    quote: str | None = None


class TypeDecision(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    type: OpportunityType
    rule: str
    field: str | None = None
    quote: str | None = None
    note: str
    facts: tuple[Fact, ...] = ()

    @property
    def label(self) -> str:
        return TYPE_LABELS[self.type]

    @property
    def group(self) -> str:
        return next((g for g, members in GROUPS.items() if self.type in members), "other")

    def fact(self, name: str) -> Fact | None:
        return next((f for f in self.facts if f.name == name), None)


def _rx(p: str) -> re.Pattern[str]:
    return re.compile(p, re.IGNORECASE)


# Title rules, in precedence order. The title is what the organization calls it.
_TITLE_RULES: tuple[tuple[OpportunityType, re.Pattern[str], str], ...] = (
    (
        OpportunityType.STUDY_LOAN,
        _rx(r"\b(study|student|education) loans?\b|\binguzanyo\b"),
        "the title names a study loan",
    ),
    (
        OpportunityType.TRAINING,
        _rx(r"\b(mentorship|mentoring|bootcamp|training programme|training program)\b"),
        "the title names training or mentorship",
    ),
    (
        OpportunityType.SCHOLARSHIP,
        _rx(
            r"\bscholar(ship)?s?\b|\bbursar(y|ies)\b"
            r"|\bgrants? for (study|students)\b|\bfully[- ]funded\b"
        ),
        "the title names a scholarship",
    ),
    (
        OpportunityType.GRADUATE_TRAINEE,
        _rx(r"\b(graduate|management) trainee\b|\btrainee programme\b|\bgraduate programme\b"),
        "the title names a graduate trainee programme",
    ),
    (
        OpportunityType.APPRENTICESHIP,
        _rx(r"\bapprentice(ship)?s?\b|\bTVET\b|\bdual training\b"),
        "the title names an apprenticeship",
    ),
    (
        OpportunityType.RESEARCH_POSITION,
        _rx(r"\bresearch (assistant|associate|placement|position)s?\b|\bRA position\b"),
        "the title names a research position",
    ),
    (
        OpportunityType.FELLOWSHIP,
        _rx(r"\bfellow(ship)?s?\b"),
        "the title names a fellowship",
    ),
    (
        OpportunityType.VOLUNTEER,
        _rx(r"\bvolunteer(ing|s)?\b"),
        "the title names volunteering",
    ),
    (
        OpportunityType.ADMISSION,
        _rx(
            r"\b(academic|study|degree|postgraduate|undergraduate) programmes?\b"
            r"|\badmissions?\b|\bintake\b"
        ),
        "the title calls for applications to a study programme",
    ),
)

_BODY_RULES = tuple(
    r for r in _TITLE_RULES if r[0] in (OpportunityType.STUDY_LOAN, OpportunityType.SCHOLARSHIP)
)

_INTERN = _rx(r"\bintern(s|ship|ships|ee)?\b|\bindustrial attachment\b|\bpracticum\b|\bplacement\b")
_PRO_TITLE = _rx(r"\bprofessional internship\b|\byoung professionals?\b|\bpost[- ]?graduate intern")
_ACAD_TITLE = _rx(
    r"\b(MBA|PhD|master'?s|undergraduate|student)\s+(intern|internship)\b"
    r"|\bmaster'?s required\b|\bindustrial attachment\b|\bpracticum\b|\bacademic internship\b"
)

# Who it is for: phrases from real calls.
_STUDENTS = _rx(
    r"\bcurrently (enrolled|pursuing|studying|registered)\b|\b(final|third|fourth|last)[- ]year\b"
    r"|\bstudents? in (their|the) (final|last)\b|\benrolled (in|at)\b|\bacademic credit\b"
    r"|\bfor credit\b|\bindustrial attachment\b|\bworking towards? an? (degree|diploma)\b"
    r"|\bstill (at|in) (university|school|college)\b|\b(undergraduate|postgraduate) students?\b"
    r"|\breturn(ing)? to (school|university|your studies)\b"
)
_GRADUATES = _rx(
    r"\b(recent(ly)?|new|fresh) graduates?\b|\bgraduated\b|\bgraduates (of|from)\b"
    r"|\b(African|Rwandan|university|young) graduates\b|\bequip graduates\b"
    r"|\bcompleted (a|an|their|your) (degree|diploma|bachelor)"
    r"|\bholders? of an? (bachelor|degree|diploma|A0|A1)\b|\byoung professionals?\b"
    r"|\b\d+\s*(months?|years?)( to \d+ (months?|years?))? of [\w\s/]{0,30}experience\b"
)

_UNPAID = _rx(r"\bunpaid\b|\bno (salary|stipend|pay)\b|\bnot paid\b|\bvoluntary basis\b")
_PAID = _rx(
    r"\b(paid|stipend|salary|allowance|remunerat\w+|compensat\w+)\b"
    r"|\b(frw|rwf|usd|us\$|\$)\s?[\d,.]+\s*(/|per)\s*(month|hour|hr|week)\b"
    r"|\bfully[- ]funded\b|\btuition (award|waiver|covered)\b|\bcovers? tuition\b"
)
_FEE_CONTEXT = _rx(r"\bfee\b")

_NUM = (
    r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
    r"|eighteen|twenty[- ]four)"
)
_DURATION = _rx(rf"\b{_NUM}[- ](week|month|year)s?\b(\s+to\s+{_NUM}\s+(week|month|year)s?)?")
_DURATION_CONTEXT = _rx(
    r"\b(intern\w*|fellowship|programme|program|placement|lasts?|duration|contract|"
    r"attachment|apprentice\w*|period|of fieldwork)\b"
)
_NOT_DURATION = _rx(r"\bexperience\b|\bevery\b|\bago\b|\bwithin\b|\bafter\b")

_REMOTE = _rx(r"\b(fully )?remote\b|\bwork from home\b|\bvirtual internship\b")
_HYBRID = _rx(r"\bhybrid\b")
_ONSITE = _rx(r"\bon-?site\b|\bin[- ]person\b|\bin the office\b")
_SEASON = _rx(r"\b(spring|summer|autumn|fall|winter)\s+(20\d\d)\b|\b(20\d\d)\s+intake\b")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?\n])\s+|\s{2,}", text) if s.strip()]


def _first(pattern: re.Pattern[str], sentences: list[str]) -> str | None:
    for s in sentences:
        if pattern.search(s):
            return s[:240]
    return None


def _audience(title: str, sentences: list[str]) -> tuple[str | None, str | None, str | None]:
    """(audience, student quote, graduate quote)."""
    stu = title if _ACAD_TITLE.search(title) else _first(_STUDENTS, sentences)
    grad = title if _PRO_TITLE.search(title) else _first(_GRADUATES, sentences)
    if stu and grad:
        return "students or graduates", stu, grad
    if stu:
        return "students still enrolled", stu, None
    if grad:
        return "graduates", None, grad
    return None, None, None


def _facts(title: str, sentences: list[str]) -> tuple[Fact, ...]:
    facts: list[Fact] = []
    who, stu, grad = _audience(title, sentences)
    if who:
        facts.append(Fact(name="audience", value=who, quote=stu or grad))

    unpaid = _first(_UNPAID, sentences)
    paid = next(
        (
            s[:240]
            for s in sentences
            if _PAID.search(s) and not (_FEE_CONTEXT.search(s) and "paid" in s.lower())
        ),
        None,
    )
    if unpaid:
        facts.append(Fact(name="pay", value="unpaid", quote=unpaid))
    elif paid:
        facts.append(Fact(name="pay", value="paid or funded", quote=paid))

    for s in sentences:
        m = _DURATION.search(s)
        if m and _DURATION_CONTEXT.search(s) and not _NOT_DURATION.search(s):
            facts.append(Fact(name="duration", value=m.group(0).lower(), quote=s[:240]))
            break

    for value, pattern in (("remote", _REMOTE), ("hybrid", _HYBRID), ("on site", _ONSITE)):
        q = _first(pattern, sentences)
        if q:
            facts.append(Fact(name="mode", value=value, quote=q))
            break

    m = _SEASON.search(title)
    if m:
        facts.append(Fact(name="season", value=m.group(0), quote=title))
    return tuple(facts)


def classify_type(c: ListingCandidate, source: Source | None = None) -> TypeDecision:
    title = (c.title.value or "").strip()
    body = c.description.value or ""
    sentences = _sentences(body)
    facts = _facts(title, sentences)

    for kind, pattern, note in _TITLE_RULES:
        if pattern.search(title):
            kept = facts
            if kind in (OpportunityType.TRAINING, OpportunityType.ADMISSION):
                # Money mentioned in a training or admissions call is about something else.
                kept = tuple(f for f in facts if f.name != "pay")
            return TypeDecision(
                type=kind, rule="title", field="title", quote=title, note=note, facts=kept
            )

    if _INTERN.search(title):
        who, stu, grad = _audience(title, sentences)
        if who == "students or graduates":
            return TypeDecision(
                type=OpportunityType.INTERNSHIP_EITHER,
                rule="audience_both",
                field="description",
                quote=stu,
                note="the listing welcomes both enrolled students and graduates",
                facts=facts,
            )
        if stu:
            return TypeDecision(
                type=OpportunityType.ACADEMIC_INTERNSHIP,
                rule="audience_students",
                field="title" if stu == title else "description",
                quote=stu,
                note="for students still enrolled in a degree or diploma",
                facts=facts,
            )
        if grad:
            return TypeDecision(
                type=OpportunityType.PROFESSIONAL_INTERNSHIP,
                rule="audience_graduates",
                field="title" if grad == title else "description",
                quote=grad,
                note="for people who have already graduated",
                facts=facts,
            )
        return TypeDecision(
            type=OpportunityType.INTERNSHIP_UNSTATED,
            rule="internship_audience_unstated",
            field="title",
            quote=title,
            note="an internship; the listing does not say whether it is for students or graduates",
            facts=facts,
        )

    # No type word in the title: the body, then what the source adapter saw.
    for kind, pattern, note in _BODY_RULES:
        q = _first(pattern, sentences)
        if q:
            return TypeDecision(
                type=kind,
                rule="description",
                field="description",
                quote=q,
                note=note.replace("the title", "the description"),
                facts=facts,
            )
    on_scholarship_page = source is not None and "scholarship" in source.name.lower()
    if c.kind is OpportunityKind.SCHOLARSHIP or on_scholarship_page:
        return TypeDecision(
            type=OpportunityType.SCHOLARSHIP,
            rule="source_kind",
            field="source",
            quote=source.name if source is not None else None,
            note="published on a scholarships page; the title gives no type word",
            facts=facts,
        )
    return TypeDecision(
        type=OpportunityType.OTHER,
        rule="no_type_words",
        note="the title and text name no opportunity type",
        facts=facts,
    )


def stage_of(graduation_year: int | None, year: int) -> str | None:
    """'student' when the CV's graduation year is this year or later, else 'graduate'."""
    if graduation_year is None:
        return None
    return "student" if graduation_year >= year else "graduate"


def stage_fit(d: TypeDecision, stage: str | None) -> tuple[str, str] | None:
    """(mark, text) when the type and the student's stage clearly clash or fit."""
    if stage is None or d.type not in INTERNSHIPS:
        return None
    if d.type is OpportunityType.ACADEMIC_INTERNSHIP:
        if stage == "student":
            return "pass", "an academic internship, and your CV says you are still studying"
        return "warn", (
            "an academic internship is usually for enrolled students; your CV says you "
            "have graduated, so check the call accepts graduates"
        )
    if d.type is OpportunityType.PROFESSIONAL_INTERNSHIP:
        if stage == "graduate":
            return "pass", "a professional internship, and your CV says you have graduated"
        return "warn", (
            "a professional internship is usually for graduates; your CV says you are "
            "still studying, so you may need to wait until you graduate"
        )
    if d.type is OpportunityType.INTERNSHIP_EITHER:
        return "pass", "open to both students and graduates"
    return "info", "the listing does not say whether it is for students or graduates"
