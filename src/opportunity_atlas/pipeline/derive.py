"""Post-crawl derivation: expiry, cross-checks, verification, score, documents.

Runs over every stored listing after all sources have been crawled, so cross-checks can
see every official source. Idempotent: same inputs give the same stored results, and
documents are keyed by their input hash.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from opportunity_atlas.documents.checklist import build_checklist
from opportunity_atlas.domain.models import ReviewStatus, Source
from opportunity_atlas.domain.profile import CandidateProfile
from opportunity_atlas.matching.crosscheck import cross_check_all
from opportunity_atlas.matching.eligibility import (
    Eligibility,
    EligibilityResult,
)
from opportunity_atlas.matching.eligibility import check as check_eligibility
from opportunity_atlas.matching.rwanda import RelevanceDecision, classify
from opportunity_atlas.matching.score import score
from opportunity_atlas.matching.verification import VerificationState, verify
from opportunity_atlas.observability import get_logger
from opportunity_atlas.storage.repository import SQLiteRepository


@dataclass
class DeriveStats:
    expired: int = 0
    cross_check_required: int = 0
    verified: int = 0
    documents: int = 0


def refresh_derived(
    repo: SQLiteRepository,
    sources: dict[str, Source],
    profile: CandidateProfile | None,
    as_of: date,
) -> DeriveStats:
    log = get_logger(stage="derive", as_of=as_of.isoformat())
    stats = DeriveStats()
    for o in repo.list_opportunities():
        if (
            o.deadline
            and o.deadline < as_of
            and o.status in (ReviewStatus.NEEDS_REVIEW, ReviewStatus.UNCERTAIN)
        ):
            repo.set_status(o.id, ReviewStatus.EXPIRED)
            stats.expired += 1
    for o in repo.list_opportunities():
        if not o.relevance_json:
            # Rows saved by an older version have no Rwanda decision yet: classify now so
            # every listing carries one, and so an old database keeps working.
            d = classify(o.candidate, sources.get(o.source_id))
            repo.update_relevance(o.id, d.category.value, d.model_dump_json())
    opps = repo.list_opportunities()
    cross = cross_check_all(opps, sources)
    for o in opps:
        cc = cross[o.id]
        relevance = RelevanceDecision.model_validate_json(o.relevance_json or "{}")
        if profile is not None:
            # Re-checked every run, so a changed profile (e.g. after a CV upload) applies
            # to listings that were stored before it.
            fresh = check_eligibility(o.candidate, profile)
            repo.update_eligibility(o.id, fresh.model_dump_json())
            elig: EligibilityResult | None = fresh
        else:
            elig = (
                EligibilityResult.model_validate_json(o.eligibility_json)
                if o.eligibility_json
                else None
            )
        ver = verify(o, sources.get(o.source_id), cc, as_of)
        sc = score(o, relevance, elig, ver, as_of)
        if cc.required:
            stats.cross_check_required += 1
            if o.status is ReviewStatus.NEEDS_REVIEW:
                repo.set_status(o.id, ReviewStatus.UNCERTAIN)
        repo.update_derived(
            o.id,
            verification_json=ver.model_dump_json(),
            cross_check_json=cc.model_dump_json(),
            cross_check_required=cc.required,
            score_json=sc.model_dump_json(),
            as_of=as_of,
        )
        if ver.state is VerificationState.VERIFIED:
            stats.verified += 1
            blocked = elig is not None and elig.outcome is Eligibility.BLOCKED
            usable = o.status not in (ReviewStatus.REJECTED, ReviewStatus.EXPIRED)
            if not blocked and usable and o.closed_at is None:
                stats.documents += int(repo.save_document(build_checklist(o, profile, elig)))
        log.info(
            "opportunity.derived",
            opportunity_id=o.id,
            decision=ver.state.value,
            cross_check=cc.status.value,
            score=sc.total,
        )
    return stats
