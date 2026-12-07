"""Explainable score. Every point comes from a named component with a reason.

The score orders the review queue; it never approves anything. A cross-check
disagreement, an unverified listing, or an unclear eligibility decision caps the
recommendation at "needs review". A not-recommended listing (rejected, expired,
closed or blocked) gets a total of 0 so it never ranks above a usable one.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import Opportunity, ReviewStatus
from opportunity_atlas.matching.eligibility import Eligibility, EligibilityResult
from opportunity_atlas.matching.rwanda import LABELS, RelevanceDecision, RwandaRelevance
from opportunity_atlas.matching.verification import VerificationResult, VerificationState

SCORE_VERSION = "score-v1"


class Recommendation(StrEnum):
    STRONG_MATCH = "strong_match"
    POSSIBLE_MATCH = "possible_match"
    NEEDS_REVIEW = "needs_review"
    NOT_RECOMMENDED = "not_recommended"


class Component(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    points: int
    max_points: int
    reason: str


class ScoreResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = SCORE_VERSION
    total: int
    components: tuple[Component, ...]
    recommendation: Recommendation
    recommendation_reason: str


_RELEVANCE_POINTS = {
    RwandaRelevance.RWANDA_BASED: 30,
    RwandaRelevance.RWANDA_LINKED_INTERNATIONAL: 25,
    RwandaRelevance.RWANDAN_ELIGIBLE_ABROAD: 20,
    RwandaRelevance.GENERAL_INTERNATIONAL: 5,
}


def score(
    o: Opportunity,
    relevance: RelevanceDecision,
    eligibility: EligibilityResult | None,
    verification: VerificationResult,
    as_of: date,
) -> ScoreResult:
    comps: list[Component] = []
    comps.append(
        Component(
            name="rwanda_relevance",
            max_points=30,
            points=_RELEVANCE_POINTS[relevance.category],
            reason=LABELS[relevance.category],
        )
    )
    if eligibility is None:
        comps.append(
            Component(name="eligibility", points=0, max_points=25, reason="no profile configured")
        )
    else:
        pts = {Eligibility.NO_BLOCKER_FOUND: 25, Eligibility.UNCLEAR: 10, Eligibility.BLOCKED: 0}[
            eligibility.outcome
        ]
        comps.append(
            Component(
                name="eligibility",
                points=pts,
                max_points=25,
                reason=eligibility.outcome.value.replace("_", " "),
            )
        )
    vpts = {
        VerificationState.VERIFIED: 25,
        VerificationState.UNVERIFIED: 8,
        VerificationState.CROSS_CHECK_REQUIRED: 0,
    }[verification.state]
    comps.append(
        Component(
            name="verification",
            points=vpts,
            max_points=25,
            reason=verification.state.value.replace("_", " "),
        )
    )
    if o.deadline is None:
        comps.append(Component(name="deadline", points=3, max_points=10, reason="deadline unknown"))
    else:
        days = (o.deadline - as_of).days
        pts = 0 if days < 0 else 2 if days < 3 else 6 if days < 14 else 10
        comps.append(
            Component(
                name="deadline",
                points=pts,
                max_points=10,
                reason=f"{days} days left" if days >= 0 else "deadline passed",
            )
        )
    c = o.candidate
    fields = (c.title, c.organization, c.apply_url, c.deadline_text, c.location)
    have = sum(1 for f in fields if f.value is not None)
    comps.append(
        Component(
            name="evidence",
            points=2 * have,
            max_points=10,
            reason=f"{have} of 5 key fields quoted from the source",
        )
    )
    total = sum(x.points for x in comps)

    if o.status in (ReviewStatus.REJECTED, ReviewStatus.EXPIRED) or o.closed_at is not None:
        rec, why = (
            Recommendation.NOT_RECOMMENDED,
            (
                "listing is closed (no longer on the official page)"
                if o.closed_at
                else f"listing is {o.status.value}"
            ),
        )
    elif eligibility is not None and eligibility.outcome is Eligibility.BLOCKED:
        rec, why = Recommendation.NOT_RECOMMENDED, "a stated requirement blocks your profile"
    elif verification.state is VerificationState.CROSS_CHECK_REQUIRED:
        rec, why = Recommendation.NEEDS_REVIEW, "official sources disagree: cross-check required"
    elif verification.state is not VerificationState.VERIFIED:
        rec, why = Recommendation.NEEDS_REVIEW, "not verified against an official source"
    elif eligibility is None or eligibility.outcome is Eligibility.UNCLEAR:
        rec, why = Recommendation.NEEDS_REVIEW, "eligibility not confirmed"
    elif relevance.category is RwandaRelevance.GENERAL_INTERNATIONAL:
        rec, why = Recommendation.NEEDS_REVIEW, "general international (outside default scope)"
    elif total >= 75:
        rec, why = Recommendation.STRONG_MATCH, "verified, no blockers found, Rwanda-relevant"
    else:
        rec, why = Recommendation.POSSIBLE_MATCH, "verified and no blockers, lower score"
    if rec is Recommendation.NOT_RECOMMENDED:
        # Gated listings sort last; the components still explain what was found.
        total = 0
    return ScoreResult(
        total=total, components=tuple(comps), recommendation=rec, recommendation_reason=why
    )
