"""robots.txt and per-host rate-limit policy. Clock and fetcher are injectable."""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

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


class RobotsRules:
    """robots.txt per RFC 9309: ``*`` and ``$`` wildcards, longest match wins, and Allow
    wins a tie. The standard library parser ignores wildcards, which silently skipped
    rules like ``Disallow: /*?id=*``.

    Group selection: the groups whose user-agent token is a case-insensitive prefix of
    our product token (the longest such token wins); otherwise the ``*`` groups. Groups
    naming the same agent are merged, as the RFC requires.
    """

    def __init__(self, body: str, user_agent: str) -> None:
        token = user_agent.split("/", 1)[0].strip().lower()
        groups: list[tuple[list[str], list[tuple[bool, str]], float | None]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        delay: float | None = None
        in_rules = False
        for raw in body.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (x.strip() for x in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if in_rules:
                    groups.append((agents, rules, delay))
                    agents, rules, delay, in_rules = [], [], None, False
                agents.append(value.lower())
            elif key in ("allow", "disallow") and agents:
                in_rules = True
                if value:  # an empty Disallow allows everything
                    rules.append((key == "allow", value))
            elif key == "crawl-delay" and agents:
                in_rules = True
                with contextlib.suppress(ValueError):
                    delay = float(value)
        if agents:
            groups.append((agents, rules, delay))

        best = max(
            (len(a) for g in groups for a in g[0] if a != "*" and token.startswith(a)),
            default=0,
        )
        chosen = (
            [
                g
                for g in groups
                if any((a != "*" and len(a) == best and token.startswith(a)) for a in g[0])
            ]
            if best
            else [g for g in groups if "*" in g[0]]
        )
        self.rules = [r for g in chosen for r in g[1]]
        delays = [g[2] for g in chosen if g[2] is not None]
        self.crawl_delay = max(delays) if delays else None

    @staticmethod
    def _pattern(rule: str) -> re.Pattern[str]:
        anchored = rule.endswith("$")
        body = rule[:-1] if anchored else rule
        regex = ".*".join(re.escape(unquote(part)) for part in body.split("*"))
        return re.compile(regex + ("$" if anchored else ""))

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        target = unquote(parts.path or "/") + (f"?{unquote(parts.query)}" if parts.query else "")
        best_len, verdict = -1, True
        for allow, rule in self.rules:
            if self._pattern(rule).match(target):
                length = len(rule)
                if length > best_len or (length == best_len and allow):
                    best_len, verdict = length, allow
        return verdict


class RobotsPolicy:
    """Caches robots.txt per host.

    If robots.txt cannot be fetched because of a 401/403 we treat the whole site as
    disallowed. Other 4xx answers (404, 410…) mean no rules (allowed), and a server
    error (5xx) means the site is unreachable, so everything is disallowed, matching
    RFC 9309 section 2.3.1. Network errors are treated as disallowed too.
    """

    def __init__(self, user_agent: str, fetch: Callable[[str], tuple[int, str]]) -> None:
        self._ua = user_agent
        self._fetch = fetch
        self._cache: dict[str, RobotsRules | bool] = {}

    def allowed(self, url: str) -> bool:
        scheme = url.split(":", 1)[0]
        host = hostname(url)
        key = f"{scheme}://{host}"
        if key not in self._cache:
            self._cache[key] = self._load(key)
        entry = self._cache[key]
        if isinstance(entry, bool):
            return entry
        return entry.allowed(url)

    def crawl_delay(self, url: str) -> float | None:
        entry = self._cache.get(f"{url.split(':', 1)[0]}://{hostname(url)}")
        if isinstance(entry, RobotsRules):
            return entry.crawl_delay
        return None

    def _load(self, origin: str) -> RobotsRules | bool:
        try:
            status, body = self._fetch(f"{origin}/robots.txt")
        except Exception:
            return False
        if status in (401, 403) or status >= 500:
            return False
        if status >= 400:
            return True
        return RobotsRules(body[:500_000], self._ua)
