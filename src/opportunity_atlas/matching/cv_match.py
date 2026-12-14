"""Match a confirmed CV profile against every stored listing, with the reasoning shown.

Each result carries the steps that produced it (Rwanda relevance, status, deadline,
eligibility rules, skill and field overlap) and a plain verification level, so the
dashboard can show *why* a listing ranks where it does and *how sure* BackToIt is about
the facts. The score itself is :func:`matching.score.score`; nothing here approves,
applies or sends anything.
"""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import Opportunity, ReviewStatus
from opportunity_atlas.domain.profile import CandidateProfile
from opportunity_atlas.matching.crosscheck import CrossCheckResult
from opportunity_atlas.matching.eligibility import Eligibility, EligibilityResult, check
from opportunity_atlas.matching.opportunity_type import (
    TYPE_HELP,
    TypeDecision,
    classify,
    profile_fit,
)
from opportunity_atlas.matching.outcomes import BONUS, Lessons
from opportunity_atlas.matching.rwanda import DEFAULT_FEED, LABELS, RelevanceDecision
from opportunity_atlas.matching.score import Recommendation, ScoreResult, score
from opportunity_atlas.matching.verification import VerificationResult, VerificationState


class Mark(StrEnum):
    OK = "pass"
    WARN = "warn"
    FAIL = "fail"
    INFO = "info"


class Step(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    mark: Mark
    text: str
    quote: str | None = None


class VerificationLevel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    level: str  # verified | partial | conflict | rejected | closed | unknown
    label: str
    passed: int
    total: int
    failed: tuple[str, ...] = ()
    deadline_source: str | None = None


class MatchResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    opportunity_id: str
    title: str
    organization: str | None
    source_id: str
    relevance: str
    in_default_feed: bool
    deadline: date | None
    days_left: int | None
    open: bool
    score: ScoreResult
    eligibility: EligibilityResult
    verification: VerificationLevel
    overlap: tuple[str, ...]
    steps: tuple[Step, ...]
    kind: TypeDecision
    kind_fits: bool | None = None
    lift: int = 0  # small lift from "learn from replies"; shown as its own step


_STOP = {"and", "of", "the", "in", "&", "science", "studies", "general"}


def _terms(profile: CandidateProfile) -> list[str]:
    """Skill names and the meaningful words of each field of study."""
    out = [s.name for s in profile.skills]
    for f in profile.fields_of_study:
        out.append(f)
        out.extend(w for w in re.split(r"[\s,/&-]+", f) if len(w) > 3 and w.lower() not in _STOP)
    unique: dict[str, str] = {}
    for t in out:
        unique.setdefault(t.lower(), t)
    return list(unique.values())


def _found(term: str, text: str) -> bool:
    if len(term) == 1:
        return bool(re.search(rf"(?:^|[\s,;/(]){re.escape(term)}(?:$|[\s,;/)])", text))
    return bool(re.search(rf"(?i)(?<![\w+#]){re.escape(term)}(?![\w+#])", text))


def verification_level(o: Opportunity, ver: VerificationResult | None) -> VerificationLevel:
    dl_check = next((c for c in ver.checks if c.name == "deadline_source"), None) if ver else None
    dl_source = dl_check.detail if dl_check and dl_check.passed else None
    if o.status is ReviewStatus.REJECTED:
        reasons = tuple(f"{s.code.replace('_', ' ')}" for s in o.decision.signals)
        return VerificationLevel(
            level="rejected",
            label="Failed security checks: do not use",
            passed=0,
            total=0,
            failed=reasons,
        )
    if ver is None:
        return VerificationLevel(level="unknown", label="Not checked yet", passed=0, total=0)
    counted = [c for c in ver.checks if not (c.name == "cross_check" and c.passed is None)]
    passed = sum(1 for c in counted if c.passed is True)
    failed = tuple(c.label for c in counted if c.passed is not True)
    if o.closed_at is not None:
        level, label = "closed", "Removed from the official page (closed)"
    elif ver.state is VerificationState.CROSS_CHECK_REQUIRED:
        level, label = "conflict", "Official sources disagree: check them yourself"
    elif ver.state is VerificationState.VERIFIED:
        level, label = "verified", f"Verified: all {len(counted)} checks passed"
    else:
        level, label = "partial", f"Partly verified: {passed} of {len(counted)} checks passed"
    return VerificationLevel(
        level=level,
        label=label,
        passed=passed,
        total=len(counted),
        failed=failed,
        deadline_source=dl_source,
    )


def match_one(o: Opportunity, profile: CandidateProfile, as_of: date) -> MatchResult:
    steps: list[Step] = []
    relevance = RelevanceDecision.model_validate_json(o.relevance_json or "{}")
    ver = (
        VerificationResult.model_validate_json(o.verification_json) if o.verification_json else None
    )
    in_feed = relevance.category in DEFAULT_FEED
    steps.append(
        Step(
            name="Rwanda relevance",
            mark=Mark.OK if in_feed else Mark.INFO,
            text=f"{LABELS[relevance.category]}: {relevance.note}",
            quote=relevance.quote,
        )
    )

    is_open = o.closed_at is None and o.status not in (ReviewStatus.REJECTED, ReviewStatus.EXPIRED)
    if o.status is ReviewStatus.REJECTED:
        steps.append(
            Step(
                name="Listing status",
                mark=Mark.FAIL,
                text="rejected by the security checks (scam or lookalike signals)",
            )
        )
    elif o.closed_at is not None:
        steps.append(
            Step(name="Listing status", mark=Mark.FAIL, text="no longer on the official page")
        )

    days_left = (o.deadline - as_of).days if o.deadline else None
    dl_ev = o.candidate.deadline_text.evidence
    if o.deadline is None:
        reason = next(
            (u for u in o.uncertainties if "deadline" in u.lower() or "announcement" in u.lower()),
            "deadline not stated",
        )
        steps.append(Step(name="Deadline", mark=Mark.WARN, text=f"unknown: {reason}"))
    elif days_left is not None and days_left < 0:
        is_open = False
        steps.append(
            Step(
                name="Deadline",
                mark=Mark.FAIL,
                text=f"passed on {o.deadline.isoformat()} ({-days_left} days ago)",
                quote=dl_ev.quote,
            )
        )
    else:
        steps.append(
            Step(
                name="Deadline",
                mark=Mark.WARN if (days_left or 0) <= 14 else Mark.OK,
                text=f"{o.deadline.isoformat()}: {days_left} days left",
                quote=dl_ev.quote,
            )
        )

    kind = classify(o.candidate)
    steps.append(
        Step(
            name="Type",
            mark=Mark.WARN if kind.type.value == "unclear" else Mark.INFO,
            text=f"{kind.label}: {TYPE_HELP[kind.type]}"
            + (f" ({kind.reason})" if kind.reason and kind.evidence else ""),
            quote=kind.evidence[0].quote if kind.evidence else None,
        )
    )
    fits, why = profile_fit(kind, profile.graduation_year, as_of)
    if why:
        steps.append(
            Step(
                name="Type fits you?",
                mark={True: Mark.OK, False: Mark.WARN, None: Mark.INFO}[fits],
                text=why,
            )
        )
    practical = [
        f"{label}: {fact.value}"
        for label, fact in (
            ("pay", kind.paid),
            ("length", kind.duration),
            ("where", kind.mode),
            ("season", kind.season),
        )
        if fact is not None
    ]
    if practical:
        facts = (kind.paid, kind.duration, kind.mode, kind.season)
        quotes = [f.quote for f in facts if f is not None]
        steps.append(
            Step(
                name="Practical details",
                mark=Mark.INFO,
                text="; ".join(practical),
                quote=" … ".join(dict.fromkeys(quotes)),
            )
        )

    elig = check(o.candidate, profile)
    if not elig.findings:
        steps.append(
            Step(
                name="Eligibility",
                mark=Mark.OK,
                text="no rule found a blocker for your profile (not a promise: read the call)",
            )
        )
    for f in elig.findings:
        mark = Mark.FAIL if f.outcome is Eligibility.BLOCKED else Mark.WARN
        steps.append(
            Step(
                name=f"Eligibility: {f.rule.replace('_', ' ')}",
                mark=mark,
                text=f.detail,
                quote=f.quote,
            )
        )

    text = " ".join(v for v in (o.candidate.title.value, o.candidate.description.value) if v)
    overlap = tuple(t for t in _terms(profile) if _found(t, text))
    steps.append(
        Step(
            name="Your skills and field",
            mark=Mark.OK if overlap else Mark.INFO,
            text=(
                "the listing mentions " + ", ".join(overlap)
                if overlap
                else "the listing text names none of your confirmed skills or field "
                "(many announcements only give details in the attached call)"
            ),
        )
    )

    level = verification_level(o, ver)
    steps.append(
        Step(
            name="How verified",
            mark={"verified": Mark.OK, "partial": Mark.WARN}.get(level.level, Mark.FAIL),
            text=level.label + (f"; not passed: {', '.join(level.failed)}" if level.failed else ""),
        )
    )

    sc = (
        score(o, relevance, elig, ver, as_of)
        if ver is not None
        else ScoreResult(
            total=0,
            components=(),
            recommendation=Recommendation.NEEDS_REVIEW,
            recommendation_reason="not derived yet",
        )
    )
    return MatchResult(
        opportunity_id=o.id,
        title=o.title,
        organization=o.organization,
        source_id=o.source_id,
        relevance=LABELS[relevance.category],
        in_default_feed=in_feed,
        deadline=o.deadline,
        days_left=days_left,
        open=is_open,
        score=sc,
        eligibility=elig,
        verification=level,
        overlap=overlap,
        steps=tuple(steps),
        kind=kind,
        kind_fits=fits,
    )


def is_duplicate(o: Opportunity) -> bool:
    """The same listing seen on another source that the cross-check picked as primary."""
    if not o.cross_check_json:
        return False
    cross = CrossCheckResult.model_validate_json(o.cross_check_json)
    return cross.primary_id not in (None, o.id)


def _with_lift(r: MatchResult, o: Opportunity, lessons: Lessons | None) -> MatchResult:
    if lessons is None or not r.open:
        return r
    g = lessons.lift_for(o)
    if g is None:
        return r
    when = f", usually within {g.median_days:.0f} days" if g.median_days is not None else ""
    step = Step(
        name="Answers you",
        mark=Mark.INFO,
        text=(
            f"{g.label} answered {g.answered} of your {g.sent} applications{when}; "
            f"your average is {lessons.answered} of {lessons.sent}. "
            f"Moved up a little (+{BONUS})."
        ),
    )
    return r.model_copy(update={"lift": BONUS, "steps": (*r.steps, step)})


def match_all(
    opportunities: list[Opportunity],
    profile: CandidateProfile,
    as_of: date,
    lessons: Lessons | None = None,
) -> list[MatchResult]:
    """Usable listings first, then by score, then by how many of your terms they name.

    A listing seen on several sources appears once (its primary copy); the review page
    keeps every copy and its cross-check.
    """
    results = [
        _with_lift(match_one(o, profile, as_of), o, lessons)
        for o in opportunities
        if o.relevance_json and not is_duplicate(o)
    ]
    results.sort(key=lambda r: (not r.open, -(r.score.total + r.lift), -len(r.overlap), r.title))
    return results
