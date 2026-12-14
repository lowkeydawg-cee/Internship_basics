"""Browser reader for official pages that only show their listings with JavaScript.

Optional (``uv sync --extra browser`` then ``uv run playwright install chromium``).
The page is first fetched with the normal polite client, so robots.txt, the rate limit,
the SSRF guard and the redirect audit all still apply. Only then is it rendered in a
headless browser where every request is checked: only HTTPS requests to the source's
official domains (plus hosts a person listed in ``render_hosts``) go through; images,
media and fonts are skipped; downloads and service workers are off; and there is a hard
time limit. The rendered HTML is then read by the usual HTML adapter, as untrusted data.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Protocol

from opportunity_atlas.domain.models import Source
from opportunity_atlas.net.http import FetchError, FetchResult
from opportunity_atlas.net.urls import UnsafeUrlError, host_matches, hostname

RENDER_TIMEOUT_MS = 20_000
MAX_RENDERED_CHARS = 2_000_000
SKIP_TYPES = frozenset({"image", "media", "font"})

Renderer = Callable[[str, tuple[str, ...], str], str]


class _Polite(Protocol):
    def get(self, url: str, min_interval: float = ..., max_bytes: int = ...) -> FetchResult: ...


class BrowserUnavailableError(FetchError):
    pass


def allowed_request(url: str, resource_type: str, allowed: tuple[str, ...]) -> bool:
    """Whether the browser may make this request while rendering an official page."""
    if resource_type in SKIP_TYPES or not url.startswith("https://"):
        return False
    try:
        return host_matches(hostname(url), allowed)
    except UnsafeUrlError:
        return False


def playwright_render(url: str, allowed: tuple[str, ...], user_agent: str) -> str:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import Route, sync_playwright
    except ImportError as exc:
        raise BrowserUnavailableError(
            "browser reader not installed: run `uv sync --extra browser` and "
            "`uv run playwright install chromium`"
        ) from exc

    def gate(route: Route) -> None:
        req = route.request
        if allowed_request(req.url, req.resource_type, allowed):
            route.continue_()
        else:
            route.abort()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                ctx = browser.new_context(
                    user_agent=user_agent,
                    accept_downloads=False,
                    service_workers="block",
                    java_script_enabled=True,
                )
                page = ctx.new_page()
                page.route("**/*", gate)
                page.goto(url, wait_until="networkidle", timeout=RENDER_TIMEOUT_MS)
                return str(page.content())[:MAX_RENDERED_CHARS]
            finally:
                browser.close()
    except PlaywrightError as exc:
        raise FetchError(f"browser reader failed: {str(exc).splitlines()[0][:200]}") from exc


class BrowserFetcher:
    """Wraps the polite client: same checks first, then a guarded render for HTML."""

    def __init__(
        self,
        polite: _Polite,
        source: Source,
        user_agent: str,
        render: Renderer = playwright_render,
    ) -> None:
        self.polite = polite
        self.source = source
        self.user_agent = user_agent
        self.render = render

    def get(self, url: str, min_interval: float = 10.0, max_bytes: int = 2_000_000) -> FetchResult:
        first = self.polite.get(url, min_interval, max_bytes)
        if "html" not in first.content_type.lower():
            return first  # PDFs and feeds are read as they are
        allowed = (*self.source.official_domains, *self.source.render_hosts)
        html = self.render(first.final_url, allowed, self.user_agent)
        return dataclasses.replace(first, text=html, content=html.encode("utf-8"))
