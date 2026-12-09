"""Source health: one verdict per source per discovery run.

``observe_page`` reads deterministic signals from a fetched page and the listings parsed
from it. ``assess_health`` is a pure decision over those signals: no network, no
database, no clock. Listing count alone never decides a state; a count change is
combined with required-field coverage, the structure fingerprint of the listing items
and parser warnings.

The one consequence that matters: only a *healthy* run with listings may count misses
toward closing. A zero-result, degraded, parser-broken, blocked or failed run never
closes anything.
"""

from __future__ import annotations

import hashlib
import json
import re
import warnings as pywarnings
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning
from defusedxml import ElementTree

from opportunity_atlas.domain.models import (
    ListingCandidate,
    Source,
    SourceHealth,
    SourceHealthState,
    SourceKind,
)
from opportunity_atlas.net.http import FetchResult

# Bump an adapter's version when its parsing changes, so a fingerprint change caused by
# our own code is not mistaken for a source redesign.
ADAPTER_VERSIONS: dict[SourceKind, str] = {
    SourceKind.HTML: "html_careers/1",
    SourceKind.RSS: "rss/1",
    SourceKind.GREENHOUSE: "greenhouse/1",
    SourceKind.LEVER: "lever/1",
}

SHARP_DROP_RATIO = 0.5  # fewer than half of the last healthy run's listings
SHARP_DROP_MIN = 2  # ... and at least this many fewer (1 -> 0 is handled as empty)
SURGE_RATIO = 3.0
SURGE_MIN = 10
COVERAGE_BROKEN = 0.5  # below this share of complete items the parse is unusable
COVERAGE_DEGRADED = 0.9
COVERAGE_FALL = 0.1  # a fall this large versus the baseline corroborates a drop
MAX_ERROR_CHARS = 300

_INCOMPATIBLE_TYPES = ("application/pdf", "image/", "audio/", "video/", "application/zip")
_INCOMPATIBLE_TYPES_TEXT = ("application/octet-stream",)


class FailureKind(StrEnum):
    BLOCKED = "blocked"
    FAILED = "failed"
    UNPARSEABLE = "unparseable"


@dataclass(frozen=True)
class PageObservation:
    """Signals read from one fetched page. Holds counts and hashes, never page text."""

    http_status: int | None
    content_type: str | None
    body_chars: int
    item_count: int
    required_field_coverage: float | None
    fingerprint: str | None
    pagination_evidence: str | None
    empty_state_marker_found: bool
    content_compatible: bool
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Baseline:
    """The last healthy run of the same source."""

    listing_count: int
    fingerprint: str | None
    adapter_version: str
    required_field_coverage: float | None


# --- signals -------------------------------------------------------------------------


def _hash(parts: list[str]) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def _skeleton(el: Tag, limit: int = 40) -> list[str]:
    """Tag names, classes and data-field markers of an element's descendants, in order."""
    out: list[str] = []
    for d in el.find_all(True, limit=limit):
        if not isinstance(d, Tag):
            continue
        cls = d.get("class")
        classes = ".".join(sorted(cls)) if isinstance(cls, list) else ""
        field = d.get("data-field")
        out.append(f"{d.name}.{classes}[{field if isinstance(field, str) else ''}]")
    return out


def _html_signals(source: Source, html: str) -> tuple[str | None, str | None, str]:
    with pywarnings.catch_warnings():
        pywarnings.simplefilter("ignore", XMLParsedAsHTMLWarning)  # a hostile page may be XML
        soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    selector = source.list_selector or "article"
    items = [i for i in soup.select(selector)[:3] if isinstance(i, Tag)]
    if items:
        parts = [selector, *(p for i in items for p in _skeleton(i))]
    else:
        body = soup.body if isinstance(soup.body, Tag) else soup
        parts = ["no-items", *(f"{c.name}" for c in body.find_all(True, limit=20))]
    pagination = None
    if soup.select_one("a[rel~=next], link[rel~=next], .pagination, nav.pager"):
        pagination = "next-page link or pagination block present; only the first page is read"
    return _hash(parts), pagination, soup.get_text(" ")


def _rss_signals(text: str) -> str | None:
    root = ElementTree.fromstring(text.encode("utf-8"))
    item = root.find(".//item")
    if item is None:
        item = root.find(".//{http://www.w3.org/2005/Atom}entry")
    children = sorted({c.tag for c in item}) if item is not None else ["no-items"]
    return _hash([str(root.tag), *map(str, children)])


def _json_signals(text: str) -> str | None:
    data = json.loads(text)
    jobs = data.get("jobs", data) if isinstance(data, dict) else data
    first = jobs[0] if isinstance(jobs, list) and jobs else None
    keys = sorted(first) if isinstance(first, dict) else ["no-items"]
    return _hash(["json", *keys])


def observe_page(
    source: Source, result: FetchResult, candidates: list[ListingCandidate]
) -> PageObservation:
    """Read health signals from a page. Never raises: unreadable structure is a warning."""
    warnings: list[str] = []
    ctype = (result.content_type or "").lower()
    text = result.text or ""
    compatible = bool(text.strip()) and not any(t in ctype for t in _INCOMPATIBLE_TYPES)
    if source.kind in (SourceKind.HTML, SourceKind.RSS) and any(
        t in ctype for t in _INCOMPATIBLE_TYPES_TEXT
    ):
        compatible = False
    fingerprint: str | None = None
    pagination: str | None = None
    visible = text
    try:
        if source.kind is SourceKind.HTML:
            fingerprint, pagination, visible = _html_signals(source, text)
        elif source.kind is SourceKind.RSS:
            fingerprint = _rss_signals(text)
        else:
            fingerprint = _json_signals(text)
    except Exception:  # malformed input of any kind: record it, never crash the run
        warnings.append("page structure could not be read")

    coverage: float | None = None
    if candidates:
        complete = sum(1 for c in candidates if c.title.value and c.apply_url.value)
        coverage = round(complete / len(candidates), 3)
        no_title = sum(1 for c in candidates if not c.title.value)
        no_link = sum(1 for c in candidates if not c.apply_url.value)
        if no_title:
            warnings.append(f"{no_title} of {len(candidates)} items have no title")
        if no_link:
            warnings.append(f"{no_link} of {len(candidates)} items have no apply link")
        links = [c.apply_url.value for c in candidates if c.apply_url.value]
        dupes = len(links) - len(set(links))
        if dupes:
            warnings.append(f"{dupes} items repeat another item's apply link")

    marker = source.empty_state_marker
    found = bool(marker) and _normalize(marker or "") in _normalize(visible)
    return PageObservation(
        http_status=result.status,
        content_type=result.content_type or None,
        body_chars=len(text),
        item_count=len(candidates),
        required_field_coverage=coverage,
        fingerprint=fingerprint,
        pagination_evidence=pagination,
        empty_state_marker_found=found,
        content_compatible=compatible,
        warnings=tuple(warnings),
    )


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


_SECRETS = re.compile(r"(sk-ant-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]{8,})")
_QUERY = re.compile(r"(https?://[^\s?#]+)[?#][^\s]*")


def redact_error(detail: str | None) -> str | None:
    """Errors may echo URLs with tokens in their query string, or secrets."""
    if not detail:
        return None
    out = _QUERY.sub(r"\1?[query removed]", _SECRETS.sub("[REDACTED]", detail))
    return out[:MAX_ERROR_CHARS]


# --- decision ------------------------------------------------------------------------


_BLOCKED_DEFAULT = "a safety or site rule stopped the fetch; nothing was read"
_BLOCKED_REASONS = {
    "RobotsDisallowedError": "robots.txt disallows this page; we do not fetch it",
    "RateLimitedError": "the site rate-limited us (HTTP 429); we back off",
    "AccessControlledError": "the page needs a login or is access-controlled; we stop",
    "SecurityPolicyError": "a safety rule (SSRF, host or path allowlist) refused the URL",
}


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def assess_health(
    *,
    source_id: str,
    run_id: str,
    retrieved_at: datetime,
    adapter_version: str,
    allow_empty: bool,
    observation: PageObservation | None,
    baseline: Baseline | None,
    failure: FailureKind | None = None,
    error_detail: str | None = None,
) -> SourceHealth:
    """Pure: the same inputs always give the same verdict."""
    detail = redact_error(error_detail)
    obs = observation
    prev = baseline.listing_count if baseline else None
    cur = obs.item_count if obs else None
    ratio = round(cur / prev, 3) if (prev and cur is not None) else None
    change = (cur - prev) if (prev is not None and cur is not None) else None

    def verdict(state: SourceHealthState, reason: str, closing: bool = False) -> SourceHealth:
        return SourceHealth(
            source_id=source_id,
            run_id=run_id,
            retrieved_at=retrieved_at,
            state=state,
            closing_allowed=closing,
            reason=reason,
            http_status=obs.http_status if obs else None,
            content_type=obs.content_type if obs else None,
            previous_count=prev,
            current_count=cur,
            count_ratio=ratio,
            absolute_change=change,
            required_field_coverage=obs.required_field_coverage if obs else None,
            pagination_evidence=obs.pagination_evidence if obs else None,
            warnings=obs.warnings if obs else (),
            fingerprint=obs.fingerprint if obs else None,
            adapter_version=adapter_version,
            error_detail=detail,
        )

    S = SourceHealthState  # noqa: N806
    if failure is FailureKind.BLOCKED:
        cause = (error_detail or "").split(":", 1)[0]
        return verdict(S.BLOCKED, _BLOCKED_REASONS.get(cause, _BLOCKED_DEFAULT))
    if failure is FailureKind.FAILED:
        return verdict(S.FAILED, "network or infrastructure failure; nothing was read")
    if failure is FailureKind.UNPARSEABLE or obs is None or cur is None:
        return verdict(S.PARSER_BROKEN, "the response could not be parsed")

    if not obs.content_compatible:
        kind = obs.content_type or "an empty body"
        return verdict(S.PARSER_BROKEN, f"response is {kind}, not something this adapter reads")

    structure_changed = bool(
        baseline
        and baseline.fingerprint
        and obs.fingerprint
        and baseline.fingerprint != obs.fingerprint
        and baseline.adapter_version == adapter_version
    )

    if cur == 0:
        if obs.empty_state_marker_found:
            return verdict(
                S.HEALTHY,
                "source shows its own no-openings notice; a zero-result run closes nothing",
            )
        if allow_empty and not (prev and prev >= SHARP_DROP_MIN):
            return verdict(
                S.HEALTHY, "source contract allows an empty page; a zero-result run closes nothing"
            )
        why = "0 listings parsed and no 'no openings' notice on the page"
        if prev:
            why += f" (last healthy run had {prev})"
        if structure_changed:
            why += "; page structure changed"
        return verdict(S.PARSER_BROKEN, why)

    cov = obs.required_field_coverage
    if cov is not None and cov < COVERAGE_BROKEN:
        return verdict(S.PARSER_BROKEN, f"only {_pct(cov)} of items have a title and an apply link")

    sharp_drop = bool(
        prev and ratio is not None and ratio < SHARP_DROP_RATIO and prev - cur >= SHARP_DROP_MIN
    )
    if sharp_drop:
        evidence: list[str] = []
        if structure_changed:
            evidence.append("item structure changed")
        if obs.warnings:
            evidence.append("parser warnings")
        if (
            cov is not None
            and baseline is not None
            and baseline.required_field_coverage is not None
            and cov < baseline.required_field_coverage - COVERAGE_FALL
        ):
            evidence.append("field coverage fell")
        if evidence:
            return verdict(
                S.PARSER_BROKEN,
                f"listings fell from {prev} to {cur} with {', '.join(evidence)}",
            )

    degraded: list[str] = []
    if sharp_drop:
        degraded.append(
            f"listings fell from {prev} to {cur} ({_pct(ratio or 0)}) with no explanation"
        )
    if prev and ratio is not None and ratio > SURGE_RATIO and cur - prev >= SURGE_MIN:
        degraded.append(f"listings jumped from {prev} to {cur}")
    if cov is not None and cov < COVERAGE_DEGRADED:
        degraded.append(f"{_pct(cov)} of items have a title and an apply link")
    if structure_changed:
        degraded.append("listing item structure changed since the last healthy run")
    if obs.warnings:
        degraded.append("; ".join(obs.warnings))
    if degraded:
        return verdict(S.DEGRADED, "; ".join(degraded) + "; closing paused")

    parsed = f"{cur} listing{'s' if cur != 1 else ''} parsed"
    if prev is None:
        return verdict(S.HEALTHY, f"{parsed}; first healthy baseline", closing=True)
    return verdict(S.HEALTHY, f"{parsed} (last healthy run: {prev})", closing=True)
