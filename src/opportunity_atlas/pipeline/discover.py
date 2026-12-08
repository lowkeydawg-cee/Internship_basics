"""Discovery slice: fetch -> parse -> normalize -> policy -> idempotent persist.

Every external dependency (fetcher, repository, clock) is injected.
"""

from __future__ import annotations

import time
from datetime import UTC, date, datetime
from typing import Protocol

from opportunity_atlas.adapters.ats import parse_greenhouse, parse_lever
from opportunity_atlas.adapters.html_careers import parse_career_page
from opportunity_atlas.adapters.rss import parse_feed
from opportunity_atlas.domain.models import (
    ATS_KINDS,
    CrawlRun,
    CrawlRunStatus,
    ListingCandidate,
    Opportunity,
    ReviewStatus,
    Source,
    SourceKind,
    SourceRole,
)
from opportunity_atlas.domain.profile import CandidateProfile
from opportunity_atlas.matching.eligibility import check as check_eligibility
from opportunity_atlas.matching.rwanda import classify as classify_relevance
from opportunity_atlas.net.http import FetchError, FetchResult, SecurityPolicyError
from opportunity_atlas.net.urls import path_allowed
from opportunity_atlas.normalize.deadline import normalize_deadline
from opportunity_atlas.normalize.dedup import canonical_apply_url, fingerprint
from opportunity_atlas.observability import get_logger
from opportunity_atlas.pipeline.enrich import enrich_candidates
from opportunity_atlas.policy.scam import FetchContext, evaluate
from opportunity_atlas.storage.repository import Repository


class Fetcher(Protocol):
    def get(self, url: str, min_interval: float = ..., max_bytes: int = ...) -> FetchResult: ...


def parse(source: Source, result: FetchResult) -> list[ListingCandidate]:
    match source.kind:
        case SourceKind.RSS:
            return parse_feed(source, result.text, result.final_url)
        case SourceKind.HTML:
            return parse_career_page(source, result.text, result.final_url)
        case SourceKind.GREENHOUSE:
            return parse_greenhouse(source, result.text, result.final_url)
        case SourceKind.LEVER:
            return parse_lever(source, result.text, result.final_url)


# A listing must be missing from this many consecutive successful runs to count as closed.
CLOSE_AFTER_MISSES = 2


def build_opportunity(
    c: ListingCandidate,
    source: Source,
    run_id: str,
    today: date,
    fetch: FetchContext,
    profile: CandidateProfile | None = None,
    document_notes: tuple[str, ...] = (),
    document_suspicious: bool = False,
) -> Opportunity:
    dl = normalize_deadline(c.deadline_text.value)
    uncertainties: list[str] = list(document_notes)
    if dl.uncertainty:
        uncertainties.append(dl.uncertainty)
    url = canonical_apply_url(c)
    fp = fingerprint(c)
    if url is None:
        uncertainties.append("no canonical apply URL; deduplicated on organization+title")
    decision = evaluate(c, source.official_domains, dl.value, today, fetch)
    for s in decision.signals:
        uncertainties.append(f"{s.code}: {s.detail}")
    relevance = classify_relevance(c, source)
    status = decision.status
    if status is ReviewStatus.NEEDS_REVIEW and (
        dl.uncertainty or url is None or document_suspicious
    ):
        # Uncertainty is preserved, never smoothed into a confident record.
        status = ReviewStatus.UNCERTAIN
    return Opportunity(
        id=fp,
        fingerprint=fp,
        canonical_url=url or str(c.source_url),
        source_id=source.id,
        title=c.title.value or "(untitled)",
        organization=c.organization.value,
        deadline=dl.value,
        status=status,
        candidate=c,
        decision=decision,
        uncertainties=tuple(uncertainties),
        first_seen_run_id=run_id,
        last_seen_run_id=run_id,
        eligibility_json=check_eligibility(c, profile).model_dump_json() if profile else None,
        relevance_category=relevance.category.value,
        relevance_json=relevance.model_dump_json(),
    )


def run_discovery(
    source: Source,
    fetcher: Fetcher,
    repo: Repository,
    today: date | None = None,
    profile: CandidateProfile | None = None,
    registry_domains: tuple[str, ...] = (),
) -> CrawlRun:
    today = today or datetime.now(UTC).date()
    run = repo.start_run(source.id)
    log = get_logger(run_id=run.id, source_id=source.id)
    started = time.monotonic()
    if not source.enabled:
        run.status = CrawlRunStatus.SKIPPED
        repo.finish_run(run)
        log.info("crawl.skipped", reason="source disabled")
        return run
    try:
        result = fetcher.get(str(source.url), source.min_interval_seconds)
        if not path_allowed(result.final_url, source.allowed_paths):
            raise SecurityPolicyError(
                f"final URL {result.final_url} is outside allowed_paths {source.allowed_paths}"
            )
        candidates = parse(source, result)
        run.fetched = len(candidates)
        ctx = FetchContext(
            result.cross_domain_redirect,
            result.final_url,
            source.board_verified if source.kind in ATS_KINDS else None,
            source.role is SourceRole.DISCOVERY_LEAD,
            registry_domains,
        )
        for e in enrich_candidates(candidates, source, fetcher):
            opp = build_opportunity(
                e.candidate, source, run.id, today, ctx, profile, e.notes, e.suspicious
            )
            created = repo.upsert_opportunity(opp)
            run.created += int(created)
            run.updated += int(not created)
            run.rejected += int(opp.status is ReviewStatus.REJECTED)
            log.info(
                "opportunity.upserted",
                opportunity_id=opp.id,
                decision=opp.status.value,
                created=created,
                signals=[s.code for s in opp.decision.signals],
            )
        if candidates:
            run.closed = repo.mark_unseen(source.id, run.id, CLOSE_AFTER_MISSES)
        else:
            # An empty result usually means the page changed shape, not that every
            # listing closed at once. Keep everything open and say so.
            log.warning("crawl.empty", reason="no listings parsed; closing skipped")
        run.status = CrawlRunStatus.SUCCEEDED
    except (FetchError, ValueError) as exc:
        run.status = CrawlRunStatus.FAILED
        run.error = f"{type(exc).__name__}: {exc}"[:500]
        log.warning("crawl.failed", error=run.error)
    finally:
        repo.finish_run(run)
    log.info(
        "crawl.finished",
        status=run.status.value,
        fetched=run.fetched,
        created=run.created,
        updated=run.updated,
        rejected=run.rejected,
        latency_ms=int((time.monotonic() - started) * 1000),
    )
    return run
