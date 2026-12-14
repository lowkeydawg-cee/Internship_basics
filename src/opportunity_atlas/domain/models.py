"""Typed domain models.

Every claim about an opportunity carries an :class:`Evidence` record. A claim either
points at a quote/selector on a specific source URL, or is explicitly marked as
missing evidence. There is no third state.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_validator

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceKind(StrEnum):
    RSS = "rss"
    HTML = "html"
    GREENHOUSE = "greenhouse"  # boards-api.greenhouse.io public job board JSON
    LEVER = "lever"  # api.lever.co public postings JSON


ATS_KINDS = frozenset({SourceKind.GREENHOUSE, SourceKind.LEVER})
DEFAULT_ATS_TITLE_PATTERN = (
    r"(?i)\b(intern|interns|internship|co-?op|placement|apprentice(ship)?)\b"
)


class SourceRole(StrEnum):
    """Authoritative = the organization's own official site or board.

    A discovery lead (search result, social post, aggregator, third-party board) can
    point at an opportunity but is never trusted as the place to apply.
    """

    AUTHORITATIVE = "authoritative"
    DISCOVERY_LEAD = "discovery_lead"


class OpportunityKind(StrEnum):
    INTERNSHIP = "internship"
    SCHOLARSHIP = "scholarship"
    UNKNOWN = "unknown"


class ReviewStatus(StrEnum):
    """Lifecycle of a listing. Nothing is ever auto-promoted past NEEDS_REVIEW."""

    NEEDS_REVIEW = "needs_review"
    UNCERTAIN = "uncertain"
    REJECTED = "rejected"
    EXPIRED = "expired"
    APPROVED = "approved"  # only set by an explicit human action


class Severity(StrEnum):
    INFO = "info"
    WARN = "warn"
    REJECT = "reject"


class Evidence(Frozen):
    """Where a claim came from. Either a quote/selector, or explicitly missing."""

    source_url: HttpUrl
    quote: str | None = None
    selector: str | None = None
    missing: bool = False

    @model_validator(mode="after")
    def _quote_or_missing(self) -> Self:
        has_pointer = bool(self.quote) or bool(self.selector)
        if has_pointer and self.missing:
            raise ValueError("evidence cannot both point at content and be marked missing")
        if not has_pointer and not self.missing:
            raise ValueError("evidence needs a quote or selector, or missing=True")
        return self

    @classmethod
    def absent(cls, source_url: str) -> Evidence:
        return cls(source_url=HttpUrl(source_url), missing=True)


class Claim(Frozen):
    """A single extracted field value plus its evidence."""

    value: str | None
    evidence: Evidence

    @model_validator(mode="after")
    def _value_requires_evidence(self) -> Self:
        if self.value is not None and self.evidence.missing:
            raise ValueError("a claim with a value must cite evidence; set value=None")
        return self


class Source(Frozen):
    """A curated public source from the registry."""

    id: NonEmptyStr
    name: NonEmptyStr
    kind: SourceKind
    url: HttpUrl
    organization: NonEmptyStr
    official_domains: tuple[NonEmptyStr, ...] = Field(min_length=1)
    min_interval_seconds: float = Field(default=10.0, ge=1.0)
    enabled: bool = True
    list_selector: str | None = None  # HTML adapter: CSS selector for one listing
    # ATS boards list every role; keep only titles matching this pattern.
    title_pattern: str | None = None
    # Set to true by a human only after confirming the organization's own careers page
    # links to this board. Until then every listing from it is held as uncertain.
    board_verified: bool = False
    board_verified_evidence: str | None = None  # URL of the page that links to the board
    role: SourceRole = SourceRole.AUTHORITATIVE
    organization_identity: str | None = None  # e.g. "Public university, Kigali, Rwanda"
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    rwanda_relevance_evidence: str | None = None  # why this source matters for Rwanda
    allowed_paths: tuple[str, ...] = ()  # path prefixes this source may be fetched from
    last_manual_verification: date | None = None
    cross_check_with: tuple[str, ...] = ()  # ids of other official sources to compare
    # HTML adapter: element whose text names the organization (e.g. a copyright line),
    # used when the page has no og:site_name.
    organization_selector: str | None = None
    # Rwanda relevance to use when a listing states no location and the text decides
    # nothing (e.g. HEC: scholarships for Rwandan citizens, usually abroad). Must be one of
    # the four category values; validated in sources.py.
    relevance_hint: str | None = None
    # Follow each listing's link to the official announcement (a PDF on an official
    # domain, inside allowed_paths) and read the deadline from it when the listing card
    # states none. HEC posts only titles and dates; the deadline is in the PDF.
    read_linked_documents: bool = False
    # Source health: a phrase the source shows when it has no openings (e.g. "There are
    # no vacancies at the moment"). Seeing it makes an empty page a healthy result.
    empty_state_marker: str | None = None
    # The source contract allows an empty page with no marker (e.g. a seasonal feed).
    allow_empty: bool = False
    # The page only shows listings with JavaScript: render it with the browser reader.
    render: bool = False
    # Extra hosts the rendered page may call (e.g. the site's own API on another
    # domain). A person adds these after checking them; nothing else is reachable.
    render_hosts: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _verified_board_needs_evidence(self) -> Self:
        if self.board_verified and not self.board_verified_evidence:
            raise ValueError("board_verified requires board_verified_evidence (a URL)")
        return self


class PolicySignal(Frozen):
    code: NonEmptyStr
    severity: Severity
    detail: str
    evidence: Evidence


class PolicyDecision(Frozen):
    status: ReviewStatus
    signals: tuple[PolicySignal, ...] = ()

    @property
    def rejected(self) -> bool:
        return self.status is ReviewStatus.REJECTED


class ListingCandidate(Frozen):
    """Output of a deterministic adapter, before policy and persistence."""

    source_id: str
    source_url: HttpUrl  # the page the listing was read from
    title: Claim
    organization: Claim
    apply_url: Claim
    deadline_text: Claim
    location: Claim
    description: Claim
    kind: OpportunityKind = OpportunityKind.UNKNOWN
    # What the official announcement (e.g. a linked PDF) says to submit, when read.
    requirements: Claim | None = None


class Opportunity(Frozen):
    """A persisted, normalized listing."""

    id: str
    fingerprint: str
    canonical_url: str
    source_id: str
    title: str
    organization: str | None
    deadline: date | None
    status: ReviewStatus
    candidate: ListingCandidate
    decision: PolicyDecision
    uncertainties: tuple[str, ...] = ()
    first_seen_run_id: str
    last_seen_run_id: str
    # JSON of matching.eligibility.EligibilityResult; None when no profile is configured.
    eligibility_json: str | None = None
    missing_runs: int = 0
    closed_at: datetime | None = None
    # Rwanda relevance is decided for every listing at build time.
    relevance_category: str | None = None
    relevance_json: str | None = None
    # Derived after all sources run (verification, cross-check, score).
    verification_json: str | None = None
    cross_check_json: str | None = None
    cross_check_required: bool = False
    score_json: str | None = None
    derived_as_of: date | None = None


class CrawlRunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class CrawlRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    source_id: str
    started_at: datetime
    finished_at: datetime | None = None
    status: CrawlRunStatus = CrawlRunStatus.RUNNING
    fetched: int = 0
    created: int = 0
    updated: int = 0
    rejected: int = 0
    closed: int = 0
    error: str | None = None


class SourceHealthState(StrEnum):
    HEALTHY = "healthy"  # responded and parsed within expected bounds
    DEGRADED = "degraded"  # responded, but counts, fields or structure changed unusually
    PARSER_BROKEN = "parser_broken"  # unusable, unexpectedly empty, or structure incompatible
    BLOCKED = "blocked"  # robots, access control, rate limit or safety rules stopped the fetch
    FAILED = "failed"  # network or infrastructure failure


class SourceHealth(Frozen):
    """One health verdict per source per discovery run. Append-only history."""

    source_id: NonEmptyStr
    run_id: NonEmptyStr
    retrieved_at: datetime
    state: SourceHealthState
    closing_allowed: bool
    reason: NonEmptyStr
    http_status: int | None = None
    content_type: str | None = None
    previous_count: int | None = None  # listings in the last healthy run
    current_count: int | None = None
    count_ratio: float | None = None
    absolute_change: int | None = None
    required_field_coverage: float | None = None  # share of items with title + apply link
    pagination_evidence: str | None = None
    warnings: tuple[str, ...] = ()
    fingerprint: str | None = None  # structure of the listing items, not their text
    adapter_version: NonEmptyStr
    error_detail: str | None = None  # redacted, truncated

    @model_validator(mode="after")
    def _only_healthy_runs_may_close(self) -> Self:
        if self.closing_allowed and self.state is not SourceHealthState.HEALTHY:
            raise ValueError("only a healthy run may allow closing listings")
        if self.closing_allowed and not self.current_count:
            raise ValueError("a zero-result run never closes listings")
        return self


def sha256_hex(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()
