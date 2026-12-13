"""Canonical URL normalization and domain helpers. Pure functions, no I/O."""

from __future__ import annotations

import posixpath
from functools import lru_cache
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import tldextract

# Query parameters that only track the visitor and never change the listing.
_TRACKING_PREFIXES = ("utm_", "mc_", "_hs")
_TRACKING_KEYS = frozenset(
    {"gclid", "fbclid", "msclkid", "ref", "ref_src", "source", "trk", "trackingid", "src"}
)


class UnsafeUrlError(ValueError):
    pass


def canonicalize_url(url: str) -> str:
    """Return a stable form of ``url`` for deduplication.

    Lowercases scheme and host, drops default ports, fragments, tracking params and
    trailing slashes, and sorts the remaining query parameters. Only http(s) is allowed,
    and URLs carrying credentials are refused.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise UnsafeUrlError(f"unsupported scheme: {scheme!r}")
    if parts.username or parts.password:
        raise UnsafeUrlError("URLs with embedded credentials are refused")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeUrlError("missing host")
    port = parts.port
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    path = parts.path or "/"
    while "//" in path:
        path = path.replace("//", "/")
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith(_TRACKING_PREFIXES) and k.lower() not in _TRACKING_KEYS
    )
    return urlunsplit((scheme, netloc, path, urlencode(query), ""))


def request_url(url: str) -> str:
    """Return ``url`` checked for safety but otherwise as the site wrote it, for fetching.

    Same refusals as canonicalize_url (only http(s), no credentials, a host); the
    fragment and tracking parameters (utm_...) are dropped, but the path and the
    rest of the query are kept exactly. A canonical form is for comparing listings;
    requesting it can loop forever on sites that redirect /feed to /feed/
    (help.unhcr.org, chevening.org and the national internship call on lmis.ippis.rw
    all do).
    """
    canonicalize_url(url)  # raises UnsafeUrlError for anything unsafe
    parts = urlsplit(url.strip())
    netloc = (parts.hostname or "").lower().rstrip(".")
    if parts.port:
        netloc = f"{netloc}:{parts.port}"
    query = urlencode(
        [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith(_TRACKING_PREFIXES) and k.lower() not in _TRACKING_KEYS
        ]
    )
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", query, ""))


def hostname(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


@lru_cache(maxsize=1)
def _psl() -> tldextract.TLDExtract:
    # Bundled Public Suffix List snapshot only: no network fetch, works offline.
    # Private suffixes (github.io, ...) are included so each tenant is its own owner.
    return tldextract.TLDExtract(
        suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
    )


def public_suffix(host: str) -> str:
    return str(_psl()(host.lower().rstrip(".")).suffix)


def registrable_domain(host: str) -> str:
    """eTLD+1 from the Public Suffix List (atlas.ac.rw, minict.gov.rw, x.co.uk).

    IP literals and hosts with no known suffix fall back to the last two labels.
    """
    h = host.lower().rstrip(".")
    ext = _psl()(h)
    if ext.suffix and ext.domain:
        return f"{ext.domain}.{ext.suffix}"
    labels = h.split(".")
    return ".".join(labels[-2:])


def host_matches(host: str, allowed: tuple[str, ...] | list[str]) -> bool:
    host = host.lower().rstrip(".")
    for domain in allowed:
        d = domain.lower().lstrip(".")
        if host == d or host.endswith("." + d):
            return True
    return False


def path_allowed(url: str, allowed_paths: tuple[str, ...] | list[str]) -> bool:
    """True if the URL path starts with one of ``allowed_paths`` (empty = any path)."""
    if not allowed_paths:
        return True
    raw = urlsplit(url).path or "/"
    # Resolve dot segments (also percent-encoded ones) before matching, so
    # "/opportunities/../admin" cannot escape the allowlist.
    decoded = unquote(raw)
    if "\\" in decoded:
        return False
    path = posixpath.normpath(decoded)
    if raw.endswith("/") and path != "/":
        path += "/"
    return any(
        path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/") or p == "/"
        for p in allowed_paths
    )
