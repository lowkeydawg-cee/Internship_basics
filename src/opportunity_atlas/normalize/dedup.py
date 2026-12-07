"""Deterministic deduplication keys."""

from __future__ import annotations

import re
import unicodedata

from opportunity_atlas.domain.models import ListingCandidate, sha256_hex
from opportunity_atlas.net.urls import UnsafeUrlError, canonicalize_url

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _norm(text: str | None) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return _NON_ALNUM.sub(" ", text.lower()).strip()


def canonical_apply_url(c: ListingCandidate) -> str | None:
    if not c.apply_url.value:
        return None
    try:
        return canonicalize_url(c.apply_url.value)
    except UnsafeUrlError:
        return None


def fingerprint(c: ListingCandidate) -> str:
    """Same listing => same fingerprint, across runs and across tracking-param noise.

    Scoped to the source, so a discovery lead can never overwrite an official row.
    Prefer the canonical apply URL. Without one, fall back to organization + title,
    which is weaker and is recorded as such by the caller.
    """
    url = canonical_apply_url(c)
    if url:
        return "u:" + sha256_hex(c.source_id, url)[:32]
    return "t:" + sha256_hex(c.source_id, _norm(c.organization.value), _norm(c.title.value))[:32]


def match_key(title: str | None) -> str:
    """Cross-source key: the same opportunity listed by two sources.

    Scoped per source by ``fingerprint``; cross-source matching uses this normalized title
    or an identical canonical apply URL.
    """
    return _norm(title)
