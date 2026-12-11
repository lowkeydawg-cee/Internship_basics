import pytest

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


def _rules(body: str, ua: str = "OpportunityAtlasBot/0.1 (+https://x)") -> RobotsPolicy:
    return RobotsPolicy(ua, lambda url: (200, body))


def test_robots_wildcards_rfc9309() -> None:
    rp = _rules(
        "User-agent: *\nDisallow: /*?id=*\nDisallow: /*.pdf$\nDisallow: /typo3temp/*\n"
        "Allow: /typo3temp/*.css\n"
    )
    assert not rp.allowed("https://x.rw/news?id=5")
    assert rp.allowed("https://x.rw/news?page=2")
    assert not rp.allowed("https://x.rw/files/a.pdf")
    assert rp.allowed("https://x.rw/files/a.pdf?download=1")  # $ anchors the end
    assert not rp.allowed("https://x.rw/typo3temp/x.js")
    assert rp.allowed("https://x.rw/typo3temp/site.css")  # longer Allow wins


def test_robots_specific_agent_group_wins_and_groups_merge() -> None:
    body = (
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: OpportunityAtlasBot\nDisallow: /private\n\n"
        "User-agent: opportunityatlasbot\nDisallow: /drafts\n"
    )
    rp = _rules(body)
    assert rp.allowed("https://x.rw/jobs")
    assert not rp.allowed("https://x.rw/private/a")
    assert not rp.allowed("https://x.rw/drafts/a")
    assert not _rules(body, "OtherBot/1").allowed("https://x.rw/jobs")


def test_robots_named_bad_bots_do_not_affect_us() -> None:
    rp = _rules("User-agent: *\nDisallow: /wp-admin/\nUser-agent: 360Spider\nDisallow:/\n")
    assert rp.allowed("https://x.rw/updates/scholarships")
    assert not rp.allowed("https://x.rw/wp-admin/x")


def test_robots_allow_wins_tie_and_empty_disallow_allows() -> None:
    assert _rules("User-agent: *\nDisallow: /a\nAllow: /a\n").allowed("https://x.rw/a")
    assert _rules("User-agent: *\nDisallow:\n").allowed("https://x.rw/anything")


def test_robots_html_body_has_no_rules() -> None:
    assert _rules("<!doctype html><div id=root></div>").allowed("https://x.rw/")


@pytest.mark.parametrize(
    ("status", "allowed"),
    [(404, True), (410, True), (401, False), (403, False), (500, False), (503, False)],
)
def test_robots_status_codes_follow_rfc_9309(status: int, allowed: bool) -> None:
    rp = RobotsPolicy("BackToItBot", lambda url: (status, ""))
    assert rp.allowed("https://example.org/jobs") is allowed
