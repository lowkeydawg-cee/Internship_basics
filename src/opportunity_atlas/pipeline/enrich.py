"""Read facts that live in an official linked document, such as a PDF announcement.

HEC lists each scholarship as a link to a PDF, and the deadline is only inside it. For a
listing with no deadline whose link is a PDF on the source's own official domain and
inside its allowed paths, fetch the PDF through the same polite, SSRF-guarded fetcher,
extract its text safely, and read the deadline with a quote. The PDF is cited as the
evidence. Nothing else in the document is acted on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit

from pydantic import HttpUrl

from opportunity_atlas.documents.deadline_reader import find_document_deadline
from opportunity_atlas.documents.textract import ExtractionError, extract_text
from opportunity_atlas.domain.models import Claim, Evidence, ReviewStatus, Severity, Source
from opportunity_atlas.net.http import FetchError
from opportunity_atlas.net.urls import host_matches, hostname, path_allowed
from opportunity_atlas.normalize.deadline import normalize_deadline
from opportunity_atlas.observability import get_logger
from opportunity_atlas.pipeline.discover import Fetcher
from opportunity_atlas.storage.repository import SQLiteRepository

NO_DEADLINE = "deadline not stated"
MAX_DOCUMENTS_PER_RUN = 25


@dataclass
class EnrichStats:
    documents_read: int = 0
    deadlines_found: int = 0
    failed: int = 0


def _eligible(url: str, source: Source) -> bool:
    if not urlsplit(url).path.lower().endswith(".pdf"):
        return False
    return host_matches(hostname(url), source.official_domains) and path_allowed(
        url, source.allowed_paths
    )


def enrich_document_deadlines(
    repo: SQLiteRepository,
    sources: dict[str, Source],
    fetcher: Fetcher,
    as_of: date,
) -> EnrichStats:
    log = get_logger(stage="enrich")
    stats = EnrichStats()
    for o in repo.list_opportunities():
        if stats.documents_read >= MAX_DOCUMENTS_PER_RUN:
            break
        src = sources.get(o.source_id)
        url = o.candidate.apply_url.value
        if src is None or o.deadline is not None or not url or not _eligible(url, src):
            continue
        if o.status not in (ReviewStatus.UNCERTAIN, ReviewStatus.NEEDS_REVIEW):
            continue
        try:
            result = fetcher.get(url, src.min_interval_seconds)
            if not path_allowed(result.final_url, src.allowed_paths) or not host_matches(
                hostname(result.final_url), src.official_domains
            ):
                raise FetchError(f"document redirected off the official site: {result.final_url}")
            doc = extract_text(result.content or result.text.encode("utf-8"))
        except (FetchError, ExtractionError) as exc:
            stats.failed += 1
            log.warning("document.unreadable", opportunity_id=o.id, error=str(exc)[:200])
            continue
        stats.documents_read += 1
        found = find_document_deadline(doc.text)
        parsed = normalize_deadline(found.value).value if found.value else None
        if parsed is None or found.quote is None:
            continue
        stats.deadlines_found += 1
        claim = Claim(
            value=found.value,
            evidence=Evidence(source_url=HttpUrl(url), quote=found.quote),
        )
        candidate = o.candidate.model_copy(update={"deadline_text": claim})
        rest = tuple(u for u in o.uncertainties if u != NO_DEADLINE)
        if found.note:
            rest = (*rest, f"deadline_from_document: {found.note}")
        warned = any(s.severity is not Severity.INFO for s in o.decision.signals)
        if parsed < as_of:
            status = ReviewStatus.EXPIRED
        elif rest or warned:
            status = ReviewStatus.UNCERTAIN
        else:
            status = ReviewStatus.NEEDS_REVIEW
        repo.update_from_document(
            o.id,
            candidate_json=candidate.model_dump_json(),
            deadline=parsed,
            status=status,
            uncertainties=rest,
        )
        log.info("document.deadline", opportunity_id=o.id, deadline=parsed.isoformat())
    return stats
