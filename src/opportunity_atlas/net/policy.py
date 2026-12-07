"""robots.txt and per-host rate-limit policy. Clock and fetcher are injectable."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.robotparser import RobotFileParser

from opportunity_atlas.net.urls import hostname

Clock = Callable[[], float]
Sleeper = Callable[[float], None]


@dataclass
class RateLimiter:
    """Enforces a minimum interval between requests to the same host."""

    clock: Clock = time.monotonic
    sleep: Sleeper = time.sleep
    _last: dict[str, float] = field(default_factory=dict)

    def wait(self, host: str, min_interval: float) -> float:
        """Block until ``host`` may be requested. Returns seconds waited."""
        now = self.clock()
        last = self._last.get(host)
        waited = 0.0
        if last is not None:
            remaining = min_interval - (now - last)
            if remaining > 0:
                self.sleep(remaining)
                waited = remaining
        self._last[host] = self.clock()
        return waited


class RobotsPolicy:
    """Caches robots.txt per host.

    If robots.txt cannot be fetched because of a 401/403 we treat the whole site as
    disallowed. A 404 means no rules (allowed), matching the robots.txt RFC 9309.
    Network errors are treated as disallowed: we would rather skip than guess.
    """

    def __init__(self, user_agent: str, fetch: Callable[[str], tuple[int, str]]) -> None:
        self._ua = user_agent
        self._fetch = fetch
        self._cache: dict[str, RobotFileParser | bool] = {}

    def allowed(self, url: str) -> bool:
        scheme = url.split(":", 1)[0]
        host = hostname(url)
        key = f"{scheme}://{host}"
        if key not in self._cache:
            self._cache[key] = self._load(key)
        entry = self._cache[key]
        if isinstance(entry, bool):
            return entry
        return entry.can_fetch(self._ua, url)

    def crawl_delay(self, url: str) -> float | None:
        entry = self._cache.get(f"{url.split(':', 1)[0]}://{hostname(url)}")
        if isinstance(entry, RobotFileParser):
            delay = entry.crawl_delay(self._ua)
            return float(delay) if delay is not None else None
        return None

    def _load(self, origin: str) -> RobotFileParser | bool:
        try:
            status, body = self._fetch(f"{origin}/robots.txt")
        except Exception:
            return False
        if status in (401, 403):
            return False
        if status >= 400:
            return True
        parser = RobotFileParser()
        parser.parse(body.splitlines())
        return parser
