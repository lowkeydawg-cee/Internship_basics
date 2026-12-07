"""SSRF protection: only public internet hosts on allowlisted domains may be fetched.

The resolver is injectable so tests never touch DNS.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from opportunity_atlas.net.urls import host_matches

Resolver = Callable[[str], list[str]]

ALLOWED_PORTS = frozenset({None, 80, 443})
# Never fetch these even if they resolve publicly (cloud metadata names, local names).
BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata.google.internal", "metadata"})


class SsrfBlockedError(Exception):
    pass


def system_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({str(info[4][0]) for info in infos})


def ip_is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


@dataclass
class SsrfGuard:
    """Checks a URL before every request, including each redirect hop."""

    allowed_domains: tuple[str, ...]
    resolver: Resolver = system_resolver
    _cache: dict[str, list[str]] = field(default_factory=dict)

    def check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"}:
            raise SsrfBlockedError(f"scheme {parts.scheme!r} not allowed")
        host = (parts.hostname or "").lower().rstrip(".")
        if not host or host in BLOCKED_HOSTNAMES or host.endswith((".local", ".internal")):
            raise SsrfBlockedError(f"host {host!r} not allowed")
        if parts.port not in ALLOWED_PORTS:
            raise SsrfBlockedError(f"port {parts.port} not allowed")
        try:
            ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            pass
        else:
            raise SsrfBlockedError("IP-literal hosts are refused; use a registered domain")
        if not host_matches(host, self.allowed_domains):
            raise SsrfBlockedError(f"host {host!r} is not on the source allowlist")
        ips = self._cache.get(host)
        if ips is None:
            try:
                ips = self.resolver(host)
            except OSError as exc:
                raise SsrfBlockedError(f"cannot resolve {host!r}: {exc}") from exc
            self._cache[host] = ips
        if not ips:
            raise SsrfBlockedError(f"{host!r} resolved to nothing")
        bad = [ip for ip in ips if not ip_is_public(ip)]
        if bad:
            raise SsrfBlockedError(f"{host!r} resolves to non-public address {bad[0]}")


def allowlist_from(domains: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted({d.lower().strip(".") for d in domains if d}))
