import httpx
import pytest

from opportunity_atlas.net.http import (
    AccessControlledError,
    FetchError,
    PoliteHttpClient,
    RobotsDisallowedError,
)
from opportunity_atlas.net.policy import RateLimiter


def make_client(handler: object, attempts: int = 3) -> PoliteHttpClient:
    sleeps: list[float] = []
    return PoliteHttpClient(
        "AtlasBot/test",
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
        max_attempts=attempts,
        rate_limiter=RateLimiter(clock=lambda: 0.0, sleep=sleeps.append),
        sleep=sleeps.append,
    )


def test_fetch_ok_sends_user_agent() -> None:
    seen: list[str] = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req.headers["user-agent"])
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text="<rss/>", headers={"content-type": "application/rss+xml"})

    r = make_client(h).get("https://example.edu/feed.xml?utm_source=x")
    assert r.status == 200
    assert r.text == "<rss/>"
    assert r.final_url == "https://example.edu/feed.xml"
    assert all(ua == "AtlasBot/test" for ua in seen)


def test_robots_disallow_blocks_fetch() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        raise AssertionError("must not fetch a disallowed page")

    with pytest.raises(RobotsDisallowedError):
        make_client(h).get("https://example.edu/feed.xml")


def test_retries_are_bounded() -> None:
    calls = {"n": 0}

    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["n"] += 1
        return httpx.Response(503)

    with pytest.raises(FetchError):
        make_client(h, attempts=3).get("https://example.edu/x")
    assert calls["n"] == 3


def test_retry_then_success() -> None:
    calls = {"n": 0}

    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["n"] += 1
        return (
            httpx.Response(429, headers={"retry-after": "1"})
            if calls["n"] == 1
            else httpx.Response(200, text="ok")
        )

    r = make_client(h).get("https://example.edu/x")
    assert r.attempts == 2
    assert r.text == "ok"


@pytest.mark.parametrize("status", [401, 403])
def test_login_or_forbidden_is_not_bypassed(status: int) -> None:
    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(status)

    with pytest.raises(AccessControlledError):
        make_client(h).get("https://example.edu/x")


def test_cross_domain_redirect_is_flagged() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.host == "example.edu":
            return httpx.Response(302, headers={"location": "https://evil.example.com/land"})
        return httpx.Response(200, text="hi")

    r = make_client(h).get("https://example.edu/x")
    assert r.cross_domain_redirect
    assert r.redirects == ("https://evil.example.com/land",)


def test_redirect_to_unsafe_scheme_refused() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "file:///etc/passwd"})

    with pytest.raises(FetchError):
        make_client(h).get("https://example.edu/x")


def test_redirect_loop_bounded() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        n = int(req.url.path.strip("/") or 0)
        return httpx.Response(302, headers={"location": f"/{n + 1}"})

    with pytest.raises(FetchError, match="too many redirects"):
        make_client(h).get("https://example.edu/0")


def test_trailing_slash_redirect_is_followed_not_looped() -> None:
    """help.unhcr.org, chevening.org and lmis.ippis.rw redirect /feed to /feed/.

    Requesting the canonical form (slash removed) used to loop until "too many
    redirects" and the source was marked failed.
    """
    seen: list[str] = []

    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        seen.append(req.url.path)
        if not req.url.path.endswith("/"):
            return httpx.Response(301, headers={"location": req.url.path + "/"})
        return httpx.Response(200, text="<rss/>")

    r = make_client(h).get("https://help.example.org/rwanda/feed/")
    assert r.status == 200
    assert seen == ["/rwanda/feed/"]  # asked for exactly what the source says
    r = make_client(h).get("https://help.example.org/rwanda/feed")
    assert r.final_url == "https://help.example.org/rwanda/feed/"
    assert r.redirects == ("https://help.example.org/rwanda/feed/",)


def test_request_url_keeps_the_path_but_refuses_unsafe_urls() -> None:
    from opportunity_atlas.net.urls import UnsafeUrlError, request_url

    assert (
        request_url("HTTPS://Help.Example.ORG/a/b/?x=1#top") == "https://help.example.org/a/b/?x=1"
    )
    for bad in ("file:///etc/passwd", "https://user:pw@example.org/", "javascript:alert(1)"):
        with pytest.raises(UnsafeUrlError):
            request_url(bad)


def test_large_job_board_is_read_whole_when_allowed() -> None:
    big = '{"jobs": [' + ",".join(['{"id": 1, "content": "' + "x" * 1000 + '"}'] * 3000) + "]}"

    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=big)

    r = make_client(h).get("https://boards-api.example.io/v1/boards/x/jobs", 0.0, 12_000_000)
    assert len(r.text) == len(big)  # 3 MB, not cut at the 2 MB page limit
