"""Polite HTTP client: robots.txt, per-host rate limits, bounded retries, redirect audit.

The httpx transport is injectable, so tests never touch the network.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpx

from opportunity_atlas.net.policy import RateLimiter, RobotsPolicy, Sleeper
from opportunity_atlas.net.ssrf import SsrfBlockedError, SsrfGuard
from opportunity_atlas.net.urls import (
    UnsafeUrlError,
    canonicalize_url,
    hostname,
    registrable_domain,
)

MAX_BODY_BYTES = 2_000_000
MAX_REDIRECTS = 5
RETRYABLE = frozenset({429, 500, 502, 503, 504})
# Statuses that mean "you need to log in / solve a challenge". We stop; we never bypass.
ACCESS_CONTROLLED = frozenset({401, 402, 403, 407, 451})


class FetchError(Exception):
    pass


class RobotsDisallowedError(FetchError):
    pass


class AccessControlledError(FetchError):
    pass


class SecurityPolicyError(FetchError):
    """SSRF guard, host allowlist or path allowlist refused the request."""


class RateLimitedError(FetchError):
    """The site kept answering 429 Too Many Requests; we back off, never push harder."""


@dataclass(frozen=True)
class FetchResult:
    requested_url: str
    final_url: str
    status: int
    text: str
    content_type: str
    redirects: tuple[str, ...] = ()
    cross_domain_redirect: bool = False
    attempts: int = 1
    latency_ms: int = 0
    # Raw body, for documents (PDF) that must not be decoded as text.
    content: bytes = b""


@dataclass
class PoliteHttpClient:
    user_agent: str
    transport: httpx.BaseTransport | None = None
    timeout: float = 15.0
    max_attempts: int = 3
    rate_limiter: RateLimiter = field(default_factory=RateLimiter)
    sleep: Sleeper = time.sleep
    # When set, every request (robots.txt and each redirect hop included) must pass it.
    guard: SsrfGuard | None = None
    _client: httpx.Client = field(init=False, repr=False)
    robots: RobotsPolicy = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.max_attempts = max(1, min(self.max_attempts, 5))
        self._client = httpx.Client(
            transport=self.transport,
            timeout=self.timeout,
            follow_redirects=False,
            headers={"User-Agent": self.user_agent, "Accept-Language": "en"},
        )
        self.robots = RobotsPolicy(self.user_agent, self._raw_get_text)

    def close(self) -> None:
        self._client.close()

    def _check(self, url: str) -> None:
        if self.guard is None:
            return
        try:
            self.guard.check(url)
        except SsrfBlockedError as exc:
            raise SecurityPolicyError(str(exc)) from exc

    def _raw_get_text(self, url: str) -> tuple[int, str]:
        self._check(url)
        resp = self._client.get(url)
        return resp.status_code, resp.text[:MAX_BODY_BYTES]

    def get(
        self, url: str, min_interval: float = 10.0, max_bytes: int = MAX_BODY_BYTES
    ) -> FetchResult:
        try:
            current = canonicalize_url(url)
        except UnsafeUrlError as exc:
            raise SecurityPolicyError(str(exc)) from exc
        start_domain = registrable_domain(hostname(current))
        redirects: list[str] = []
        started = time.monotonic()
        attempts = 0
        while True:
            self._check(current)
            if not self.robots.allowed(current):
                raise RobotsDisallowedError(current)
            delay = max(min_interval, self.robots.crawl_delay(current) or 0.0)
            resp, attempts_here = self._get_with_retries(current, delay)
            attempts += attempts_here
            if resp.is_redirect and "location" in resp.headers:
                if len(redirects) >= MAX_REDIRECTS:
                    raise FetchError("too many redirects")
                nxt = urljoin(current, resp.headers["location"])
                try:
                    nxt = canonicalize_url(nxt)
                except UnsafeUrlError as exc:
                    raise SecurityPolicyError(f"unsafe redirect: {exc}") from exc
                redirects.append(nxt)
                current = nxt
                continue
            break
        if resp.status_code in ACCESS_CONTROLLED:
            raise AccessControlledError(f"{resp.status_code} at {current}")
        if resp.status_code == 429:
            raise RateLimitedError(f"HTTP 429 at {current}")
        if resp.status_code >= 400:
            raise FetchError(f"HTTP {resp.status_code} at {current}")
        if max_bytes != MAX_BODY_BYTES and len(resp.content) > max_bytes:
            # A document cut short cannot be parsed; say so instead of half-reading it.
            raise FetchError(f"document larger than {max_bytes} bytes at {current}")
        raw = resp.content[:max_bytes]
        body = raw.decode(resp.encoding or "utf-8", errors="replace")
        return FetchResult(
            requested_url=url,
            final_url=current,
            status=resp.status_code,
            text=body,
            content_type=resp.headers.get("content-type", ""),
            redirects=tuple(redirects),
            cross_domain_redirect=registrable_domain(hostname(current)) != start_domain,
            attempts=attempts,
            latency_ms=int((time.monotonic() - started) * 1000),
            content=raw,
        )

    def _get_with_retries(self, url: str, min_interval: float) -> tuple[httpx.Response, int]:
        last_exc: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            self.rate_limiter.wait(hostname(url), min_interval)
            try:
                resp = self._client.get(url)
            except httpx.TransportError as exc:
                last_exc = exc
            else:
                if resp.status_code not in RETRYABLE or attempt == self.max_attempts:
                    return resp, attempt
                retry_after = resp.headers.get("retry-after", "")
                if retry_after.isdigit():
                    self.sleep(min(float(retry_after), 300.0))
                    continue
            self.sleep(min(2.0**attempt, 60.0))
        raise FetchError(f"giving up on {url} after {self.max_attempts} attempts: {last_exc}")
