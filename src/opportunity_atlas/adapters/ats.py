"""Applicant-tracking-system board adapters (Greenhouse, Lever).

Both expose public, unauthenticated JSON for a company's open postings, so no HTML
scraping is needed. Payloads are still untrusted data: every field is cleaned and every
claim carries a JSON-path selector as evidence.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

from opportunity_atlas.adapters.common import (
    claim,
    clean_text,
    find_labeled,
    guess_kind,
    html_to_text,
)
from opportunity_atlas.domain.models import (
    DEFAULT_ATS_TITLE_PATTERN,
    ListingCandidate,
    OpportunityKind,
    Source,
)

MAX_POSTINGS = 2000
REGISTRY_ORG = "registry:organization"  # evidence pointer: curated by a human


class BoardParseError(ValueError):
    pass


def _load(text: str) -> Any:
    stripped = text.lstrip()
    if stripped.startswith("<"):
        # Lever occasionally answers HTML even with mode=json. Fail the run; retry later.
        raise BoardParseError("expected JSON, got HTML")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise BoardParseError(f"invalid JSON: {exc}") from exc


def _str(v: Any) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _decode_entities(text: str) -> str:
    """Greenhouse entity-encodes HTML, sometimes twice. Unescape until stable (max 3)."""
    for _ in range(3):
        nxt = html.unescape(text)
        if nxt == text:
            break
        text = nxt
    return text


def _title_ok(source: Source, title: str | None) -> bool:
    if not title:
        return False
    return re.search(source.title_pattern or DEFAULT_ATS_TITLE_PATTERN, title) is not None


def _candidate(
    source: Source,
    url: str,
    path: str,
    *,
    title: str | None,
    org: str | None,
    org_selector: str,
    apply_url: str | None,
    apply_selector: str,
    location: str | None,
    location_selector: str,
    description: str | None,
    description_selector: str,
) -> ListingCandidate:
    deadline = find_labeled(description or "", "deadline")
    kind = guess_kind(title or "", "")
    return ListingCandidate(
        source_id=source.id,
        source_url=source.url,
        title=claim(url, title, quote=title, selector=f"{path}.title"),
        organization=claim(url, org, quote=org, selector=org_selector),
        apply_url=claim(url, apply_url, selector=apply_selector),
        deadline_text=claim(
            url, deadline[0] if deadline else None, quote=deadline[1] if deadline else None
        ),
        location=claim(url, location, quote=location, selector=location_selector),
        description=claim(url, description, selector=description_selector),
        kind=kind if kind is not OpportunityKind.UNKNOWN else OpportunityKind.INTERNSHIP,
    )


def parse_greenhouse(source: Source, text: str, url: str) -> list[ListingCandidate]:
    data = _load(text)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        raise BoardParseError("Greenhouse payload has no 'jobs' list")
    out: list[ListingCandidate] = []
    for i, job in enumerate(jobs[:MAX_POSTINGS]):
        if not isinstance(job, dict):
            continue
        title = clean_text(_str(job.get("title")) or "") or None
        if not _title_ok(source, title):
            continue
        path = f"jobs[{i}]"
        loc = job.get("location")
        location = (
            clean_text(_str(loc.get("name")) or "") or None if isinstance(loc, dict) else None
        )
        content = _str(job.get("content"))
        description = html_to_text(_decode_entities(content)) if content else None
        org = _str(job.get("company_name"))
        out.append(
            _candidate(
                source,
                url,
                path,
                title=title,
                org=clean_text(org) if org else source.organization,
                org_selector=f"{path}.company_name" if org else REGISTRY_ORG,
                apply_url=_str(job.get("absolute_url")),
                apply_selector=f"{path}.absolute_url",
                location=location,
                location_selector=f"{path}.location.name",
                description=description or None,
                description_selector=f"{path}.content",
            )
        )
    return out


def parse_lever(source: Source, text: str, url: str) -> list[ListingCandidate]:
    data = _load(text)
    if not isinstance(data, list):
        raise BoardParseError("Lever payload is not a list of postings")
    out: list[ListingCandidate] = []
    for i, post in enumerate(data[:MAX_POSTINGS]):
        if not isinstance(post, dict):
            continue
        title = clean_text(_str(post.get("text")) or "") or None
        if not _title_ok(source, title):
            continue
        path = f"[{i}]"
        cats = post.get("categories") if isinstance(post.get("categories"), dict) else {}
        location = _str(cats.get("location")) if isinstance(cats, dict) else None
        parts = [_str(post.get("descriptionPlain"))]
        for lst in post.get("lists") or []:
            if isinstance(lst, dict):
                parts.append(_str(lst.get("text")))
                body = _str(lst.get("content"))
                parts.append(html_to_text(body) if body else None)
        parts.append(_str(post.get("additionalPlain")))
        description = clean_text("\n".join(p for p in parts if p), keep_lines=True) or None
        out.append(
            _candidate(
                source,
                url,
                path,
                # Lever postings carry no company name: it comes from the curated registry,
                # and is only trusted once a human has verified the board (board_verified).
                title=title,
                org=source.organization,
                org_selector=REGISTRY_ORG,
                apply_url=_str(post.get("hostedUrl")) or _str(post.get("applyUrl")),
                apply_selector=f"{path}.hostedUrl",
                location=clean_text(location) if location else None,
                location_selector=f"{path}.categories.location",
                description=description,
                description_selector=f"{path}.descriptionPlain",
            )
        )
    return out
