"""Canonical URL normalization and domain helpers. Pure functions, no I/O."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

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


def hostname(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def registrable_domain(host: str) -> str:
    """Approximate eTLD+1 without a public-suffix download.

    Handles common two-level suffixes (co.uk, ac.uk, com.au, ...). Good enough for
    comparing against curated ``official_domains``; not a security boundary on its own.
    """
    labels = host.lower().rstrip(".").split(".")
    if len(labels) <= 2:
        return ".".join(labels)
    two_level = {"co", "ac", "gov", "edu", "org", "com", "net"}
    if labels[-2] in two_level and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def host_matches(host: str, allowed: tuple[str, ...] | list[str]) -> bool:
    host = host.lower().rstrip(".")
    for domain in allowed:
        d = domain.lower().lstrip(".")
        if host == d or host.endswith("." + d):
            return True
    return False
