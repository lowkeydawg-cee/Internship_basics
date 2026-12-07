from opportunity_atlas.net.policy import RateLimiter, RobotsPolicy


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


def test_rate_limiter_waits_per_host() -> None:
    c = FakeClock()
    rl = RateLimiter(clock=c.now, sleep=c.sleep)
    assert rl.wait("a.edu", 10) == 0
    c.t += 3
    assert rl.wait("a.edu", 10) == 7
    assert rl.wait("b.edu", 10) == 0  # other host unaffected


ROBOTS = "User-agent: *\nDisallow: /private\nCrawl-delay: 20\n"


def test_robots_disallow_and_crawl_delay() -> None:
    rp = RobotsPolicy("AtlasBot", lambda url: (200, ROBOTS))
    assert rp.allowed("https://x.edu/jobs")
    assert not rp.allowed("https://x.edu/private/1")
    assert rp.crawl_delay("https://x.edu/jobs") == 20


def test_robots_404_means_allowed() -> None:
    assert RobotsPolicy("A", lambda url: (404, "")).allowed("https://x.edu/a")


def test_robots_forbidden_means_disallowed() -> None:
    assert not RobotsPolicy("A", lambda url: (403, "")).allowed("https://x.edu/a")


def test_robots_network_error_means_disallowed() -> None:
    def boom(url: str) -> tuple[int, str]:
        raise OSError("down")

    assert not RobotsPolicy("A", boom).allowed("https://x.edu/a")


def test_robots_cached_per_origin() -> None:
    calls: list[str] = []

    def fetch(url: str) -> tuple[int, str]:
        calls.append(url)
        return 200, ""

    rp = RobotsPolicy("A", fetch)
    rp.allowed("https://x.edu/a")
    rp.allowed("https://x.edu/b")
    assert calls == ["https://x.edu/robots.txt"]
