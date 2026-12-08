from pathlib import Path

import pytest
from conftest import FIXTURES, RSS_URL, TODAY
from pydantic import HttpUrl

from opportunity_atlas.cli import FixtureFetcher
from opportunity_atlas.domain.models import CrawlRunStatus, ReviewStatus, Source, SourceKind
from opportunity_atlas.domain.profile import load_profile
from opportunity_atlas.matching.eligibility import Eligibility, EligibilityResult
from opportunity_atlas.net.http import FetchResult
from opportunity_atlas.pipeline.discover import run_discovery
from opportunity_atlas.sources import RegistryError, load_registry
from opportunity_atlas.storage.repository import SQLiteRepository

GH_URL = "https://boards-api.greenhouse.io/v1/boards/atlasdemoacme/jobs?content=true"
PROFILE = load_profile(FIXTURES / "profile_demo.toml")


@pytest.fixture
def gh() -> Source:
    return Source(
        id="gh",
        name="Acme GH",
        kind=SourceKind.GREENHOUSE,
        url=HttpUrl(GH_URL),
        organization="Acme Robotics",
        official_domains=("acme-robotics.example.org",),
    )


class ScriptedFetcher:
    """Serves a different body on each call, to simulate listings disappearing."""

    def __init__(self, bodies: list[str]) -> None:
        self.bodies = bodies

    def get(self, url: str, min_interval: float = 0, max_bytes: int = 0) -> FetchResult:
        return FetchResult(url, url, 200, self.bodies.pop(0), "text/xml")


def feed(*items: str) -> str:
    body = "".join(
        f"<item><title>{t} Internship</title><link>https://scholarships.example.edu/{t}</link>"
        "<description>Deadline: 1 May 2027</description></item>"
        for t in items
    )
    return f"<rss><channel><title>Example University</title>{body}</channel></rss>"


def test_unverified_board_holds_listings_uncertain(gh: Source, repo: SQLiteRepository) -> None:
    run_discovery(gh, FixtureFetcher({GH_URL: FIXTURES / "ats/greenhouse_board.json"}), repo, TODAY)
    opps = repo.list_opportunities()
    assert len(opps) == 4
    assert all("ats_board_unverified" in {s.code for s in o.decision.signals} for o in opps)
    assert all(o.status is ReviewStatus.UNCERTAIN for o in opps)


def test_verified_board_reaches_needs_review(gh: Source, repo: SQLiteRepository) -> None:
    src = gh.model_copy(
        update={
            "board_verified": True,
            "board_verified_evidence": "https://acme-robotics.example.org/jobs",
        }
    )
    run_discovery(
        src, FixtureFetcher({GH_URL: FIXTURES / "ats/greenhouse_board.json"}), repo, TODAY
    )
    s = {o.title: o.status for o in repo.list_opportunities()}
    assert s["Software Engineering Intern (Summer 2027)"] is ReviewStatus.NEEDS_REVIEW


def test_verified_flag_requires_evidence() -> None:
    with pytest.raises(ValueError, match="board_verified_evidence"):
        Source(
            id="x",
            name="x",
            kind=SourceKind.GREENHOUSE,
            url=HttpUrl(GH_URL),
            organization="X",
            official_domains=("x.org",),
            board_verified=True,
        )


def test_eligibility_stored_per_listing(gh: Source, repo: SQLiteRepository) -> None:
    run_discovery(
        gh,
        FixtureFetcher({GH_URL: FIXTURES / "ats/greenhouse_board.json"}),
        repo,
        TODAY,
        profile=PROFILE,
    )
    got = {
        o.title: EligibilityResult.model_validate_json(o.eligibility_json or "").outcome
        for o in repo.list_opportunities()
    }
    assert got["Software Engineering Intern (Summer 2027)"] is Eligibility.NO_BLOCKER_FOUND
    assert got["Hardware Intern - Defense Programs"] is Eligibility.BLOCKED
    assert got["Data Science Intern"] is Eligibility.BLOCKED
    assert got["Research Intern, Perception (PhD)"] is Eligibility.BLOCKED


def test_no_profile_means_no_eligibility(gh: Source, repo: SQLiteRepository) -> None:
    run_discovery(gh, FixtureFetcher({GH_URL: FIXTURES / "ats/greenhouse_board.json"}), repo, TODAY)
    assert all(o.eligibility_json is None for o in repo.list_opportunities())


def test_listing_closes_after_two_missed_runs(rss_source: Source, repo: SQLiteRepository) -> None:
    f = ScriptedFetcher([feed("a", "b"), feed("a"), feed("a"), feed("a", "b")])
    run_discovery(rss_source, f, repo, TODAY)
    second = run_discovery(rss_source, f, repo, TODAY)
    b = next(o for o in repo.list_opportunities() if o.title.startswith("b"))
    assert b.closed_at is None
    assert b.missing_runs == 1
    assert second.closed == 0
    third = run_discovery(rss_source, f, repo, TODAY)
    assert third.closed == 1
    assert [o.title for o in repo.list_opportunities(include_closed=False)] == ["a Internship"]
    stored = repo.get_run(third.id)
    assert stored is not None
    assert stored.closed == 1
    run_discovery(rss_source, f, repo, TODAY)  # b comes back: reopened
    b = next(o for o in repo.list_opportunities() if o.title.startswith("b"))
    assert b.closed_at is None
    assert b.missing_runs == 0


def test_empty_page_never_closes_everything(rss_source: Source, repo: SQLiteRepository) -> None:
    f = ScriptedFetcher([feed("a"), feed(), feed()])
    for _ in range(3):
        assert run_discovery(rss_source, f, repo, TODAY).status is CrawlRunStatus.SUCCEEDED
    assert repo.list_opportunities()[0].closed_at is None


def test_failed_run_never_closes(rss_source: Source, repo: SQLiteRepository) -> None:
    f = ScriptedFetcher([feed("a"), "<broken", "<broken"])
    for _ in range(3):
        run_discovery(rss_source, f, repo, TODAY)
    assert repo.list_opportunities()[0].missing_runs == 0


def test_closed_only_counts_its_own_source(rss_source: Source, repo: SQLiteRepository) -> None:
    other = rss_source.model_copy(update={"id": "other"})
    run_discovery(other, ScriptedFetcher([feed("z")]), repo, TODAY)
    f = ScriptedFetcher([feed("a"), feed("a"), feed("a")])
    for _ in range(3):
        run_discovery(rss_source, f, repo, TODAY)
    z = next(o for o in repo.list_opportunities() if o.title.startswith("z"))
    assert z.closed_at is None


def test_registry_ats_host_rules(tmp_path: Path) -> None:
    p = tmp_path / "s.toml"
    p.write_text(
        '[[source]]\nid="g"\nname="g"\nkind="greenhouse"\n'
        'url="https://evil.example.com/v1/boards/x/jobs"\norganization="X"\n'
        'official_domains=["x.org"]\n'
    )
    with pytest.raises(RegistryError, match="API host"):
        load_registry(p)


def test_shipped_registry_has_ats_demo_sources() -> None:
    reg = load_registry(FIXTURES / "legacy_sources.toml", strict=False)
    assert reg["demo-acme-greenhouse"].kind is SourceKind.GREENHOUSE
    assert reg["demo-labs-lever"].board_verified is False
    assert RSS_URL  # keeps the shared constant import meaningful
