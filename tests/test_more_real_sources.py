"""The 12 real sources added on 2026-12-10, parsed from snapshots in demo/real/."""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path

import pytest

from opportunity_atlas.adapters.html_careers import parse_career_page
from opportunity_atlas.adapters.rss import parse_feed
from opportunity_atlas.cli import FixtureFetcher
from opportunity_atlas.domain.models import Opportunity, Source, SourceKind, SourceRole
from opportunity_atlas.pipeline.discover import run_discovery
from opportunity_atlas.sources import load_registry
from opportunity_atlas.storage.repository import SQLiteRepository

ROOT = Path(__file__).parents[1]
REAL = ROOT / "demo/real"
AS_OF = date(2026, 12, 10)
NEW = {
    "rw-unhcr-help": ("unhcr_rwanda_feed.xml", 10),
    "rw-ur-announcements": ("ur_backend.xml", 2),
    "rw-ughe-careers": ("ughe_careers.html", 2),
    "rw-oaf-greenhouse": ("oaf_greenhouse.json", 2),
    "rw-zipline-greenhouse": ("zipline_greenhouse.json", 15),
    "lead-reliefweb-rwanda": ("reliefweb_rwanda_intern.xml", 1),
    "lead-jobinrwanda": ("jobinrwanda_home.html", 0),
    "rw-cmu-africa-mcf": ("cmu_africa_mcf.html", 1),
    "rw-ur-mcfsp-site": ("mcfsp_home.html", 1),
    "gb-chevening": ("chevening_scholarships.html", 1),
    "gb-commonwealth-masters": ("cscuk_masters.html", 1),
    "rw-aims-news": ("aims_feed.xml", 0),
}


@pytest.fixture(scope="module")
def registry() -> dict[str, Source]:
    return load_registry(ROOT / "config/sources.toml")


def _crawl(src: Source, registry: dict[str, Source]) -> list[Opportunity]:
    repo = SQLiteRepository(":memory:")
    try:
        fetcher = FixtureFetcher({str(src.url): REAL / NEW[src.id][0]})
        domains = tuple(sorted({d for s in registry.values() for d in s.official_domains}))
        run = run_discovery(src, fetcher, repo, AS_OF, registry_domains=domains)
        assert run.status.value == "succeeded", run.error
        return repo.list_opportunities()
    finally:
        repo.close()


def test_fifteen_real_sources(registry: dict[str, Source]) -> None:
    real = [s for s in registry.values() if not s.id.startswith("demo-")]
    assert len(real) >= 15
    for src in real:
        assert src.min_interval_seconds >= 30
        assert "atlas-demo" not in str(src.url)


@pytest.mark.parametrize("sid", sorted(NEW))
def test_new_source_parses_its_snapshot(sid: str, registry: dict[str, Source]) -> None:
    src = registry[sid]
    found = _crawl(src, registry)
    assert len(found) == NEW[sid][1]
    for o in found:
        assert o.title
        ev = o.candidate.title.evidence
        assert ev.quote or ev.selector


def test_every_real_snapshot_is_replayed_by_the_demo() -> None:
    runs = tomllib.loads((ROOT / "config/demo_runs.toml").read_text())["run"]
    registry = load_registry(ROOT / "config/sources.toml")
    for run in runs:
        for sid, (fn, _) in NEW.items():
            assert run[str(registry[sid].url)] == f"demo/real/{fn}"


def test_leads_are_never_authoritative(registry: dict[str, Source]) -> None:
    assert registry["lead-reliefweb-rwanda"].role is SourceRole.DISCOVERY_LEAD
    assert registry["lead-jobinrwanda"].role is SourceRole.DISCOVERY_LEAD


def test_job_boards_are_verified_from_the_official_site(registry: dict[str, Source]) -> None:
    evidence = {
        "rw-oaf-greenhouse": "https://oneacrefund.org/",
        "rw-zipline-greenhouse": "https://www.zipline.com/",
    }
    for sid, site in evidence.items():
        assert registry[sid].kind is SourceKind.GREENHOUSE
        assert registry[sid].board_verified
        assert (registry[sid].board_verified_evidence or "").startswith(site)
    assert "/boards/oneacrefund/" in str(registry["rw-oaf-greenhouse"].url)


def test_one_acre_fund_kigali_intern_is_rwanda_based(registry: dict[str, Source]) -> None:
    found = {o.title.strip(): o for o in _crawl(registry["rw-oaf-greenhouse"], registry)}
    assert "Learning and Development Intern" in found
    kigali = found["Learning and Development Intern"]
    assert kigali.relevance_category == "rwanda_based"


def test_university_feed_keeps_calls_and_drops_results(registry: dict[str, Source]) -> None:
    titles = [o.title for o in _crawl(registry["rw-ur-announcements"], registry)]
    assert all("call for applications" in t.lower() for t in titles)
    assert not any("result" in t.lower() or "shortlist" in t.lower() for t in titles)


def test_job_board_card_title_comes_from_link_text(registry: dict[str, Source]) -> None:
    src = registry["lead-jobinrwanda"].model_copy(update={"title_pattern": None})
    html = (REAL / "jobinrwanda_home.html").read_text()
    found = parse_career_page(src, html, str(src.url))
    assert len(found) > 100
    first = found[0]
    assert first.title.value == "Farm Manager"
    assert first.apply_url.value == "https://www.jobinrwanda.com/job/farm-manager-6"


def test_rss_deadline_can_come_from_the_title(registry: dict[str, Source]) -> None:
    src = registry["rw-unhcr-help"]
    found = parse_feed(src, (REAL / "unhcr_rwanda_feed.xml").read_text(), str(src.url))
    duo = next(c for c in found if "Duolingo" in (c.title.value or ""))
    assert duo.deadline_text.value == "11 December"
    assert duo.deadline_text.evidence.quote


def test_ughe_internships_link_to_partners_in_health(registry: dict[str, Source]) -> None:
    found = _crawl(registry["rw-ughe-careers"], registry)
    assert {o.title for o in found} == {
        "Campus Communications Intern",
        "Administrative and Projects Intern",
    }
    assert all(
        (o.candidate.apply_url.value or "").startswith("https://www.pih.org/") for o in found
    )
