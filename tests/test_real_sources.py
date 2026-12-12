"""Real Rwandan sources, parsed from page snapshots saved on 2026-12-07 (demo/real/)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from opportunity_atlas.adapters.common import find_labeled
from opportunity_atlas.cli import FixtureFetcher
from opportunity_atlas.domain.models import Opportunity, ReviewStatus, Source
from opportunity_atlas.matching.rwanda import RwandaRelevance
from opportunity_atlas.net.policy import RobotsPolicy
from opportunity_atlas.pipeline.discover import run_discovery
from opportunity_atlas.sources import RegistryError, load_registry
from opportunity_atlas.storage.repository import SQLiteRepository

ROOT = Path(__file__).parents[1]
REAL = ROOT / "demo/real"
AS_OF = date(2026, 12, 7)
UA = "OpportunityAtlasBot/0.1 (+https://github.com/lowkeydawg-cee/Internship_basics)"
FILES = {
    "rw-hec-scholarships": "hec_scholarships.html",
    "rw-ur-mcfsp": "mcfsprec_home.html",
    "rw-national-internship": "lmis_internship_programme.html",
}


@pytest.fixture(scope="module")
def registry() -> dict[str, Source]:
    return load_registry(ROOT / "config/sources.toml")


def _crawl(src: Source, registry: dict[str, Source]) -> list[Opportunity]:
    repo = SQLiteRepository(":memory:")
    try:
        fetcher = FixtureFetcher({str(src.url): REAL / FILES[src.id]})
        domains = tuple(sorted({d for s in registry.values() for d in s.official_domains}))
        run = run_discovery(src, fetcher, repo, AS_OF, registry_domains=domains)
        assert run.status.value == "succeeded", run.error
        return repo.list_opportunities()
    finally:
        repo.close()


def test_real_sources_registered_with_provenance(registry: dict[str, Source]) -> None:
    for sid in FILES:
        src = registry[sid]
        assert src.role.value == "authoritative"
        assert src.country == "RW"
        assert src.last_manual_verification == AS_OF
        assert src.organization_identity
        assert src.rwanda_relevance_evidence
        assert src.allowed_paths
        assert src.min_interval_seconds >= 30


def test_hec_lists_ten_announcements(registry: dict[str, Source]) -> None:
    opps = _crawl(registry["rw-hec-scholarships"], registry)
    assert len(opps) == 10
    titles = {o.title for o in opps}
    assert "2026 COMMONWEALTH SCHOLARSHIPS IN THE UNITED KINGDOM" in titles
    for o in opps:
        assert o.organization == "Higher Education Council"
        assert o.canonical_url.startswith("https://www.hec.gov.rw/fileadmin/user_upload/")
        assert o.canonical_url.endswith(".pdf")
        # Deadlines are inside the PDFs, so every listing stays uncertain, never guessed.
        assert o.deadline is None
        assert o.status is ReviewStatus.UNCERTAIN
        assert "deadline not stated" in o.uncertainties
        assert not [s for s in o.decision.signals if s.severity.value == "reject"]


def test_hec_nominations_are_linked_vs_study_loans(registry: dict[str, Source]) -> None:
    opps = _crawl(registry["rw-hec-scholarships"], registry)
    by_title = {o.title: o.relevance_category for o in opps}
    loans = [t for t in by_title if re.search(r"(?i)study loan|inguzanyo", t)]
    assert len(loans) == 2
    for title, cat in by_title.items():
        expected = (
            RwandaRelevance.RWANDA_BASED
            if title in loans
            else RwandaRelevance.RWANDA_LINKED_INTERNATIONAL
        )
        assert cat == expected.value, title


def test_ur_mastercard_intakes_are_past_their_window(registry: dict[str, Source]) -> None:
    opps = {o.title: o for o in _crawl(registry["rw-ur-mcfsp"], registry)}
    assert set(opps) == {"Postgraduate Scholarships", "Undergraduate Scholarships"}
    assert opps["Postgraduate Scholarships"].deadline == date(2026, 8, 25)
    assert opps["Undergraduate Scholarships"].deadline == date(2026, 10, 12)
    for o in opps.values():
        assert o.status is ReviewStatus.EXPIRED
        assert o.relevance_category == RwandaRelevance.RWANDA_BASED.value
        assert o.organization == (
            "Mastercard Foundation Scholars Program at the University of Rwanda"
        )
        assert o.canonical_url.startswith("https://mcfsprecruitment.ur.ac.rw/")


def test_national_internship_programme(registry: dict[str, Source]) -> None:
    (o,) = _crawl(registry["rw-national-internship"], registry)
    assert o.title == "NATIONAL PROFESSIONAL INTERNSHIP PROGRAMME"
    assert o.relevance_category == RwandaRelevance.RWANDA_BASED.value
    codes = {s.code for s in o.decision.signals}
    # The page links to http://www.rdb.rw/ (no HTTPS): a real finding, kept visible.
    assert "insecure_apply_url" in codes
    # "Transportation Facilitation: Frw 50,000 monthly" is a stipend, not a fee.
    assert "fee_request" not in codes
    assert o.status is ReviewStatus.UNCERTAIN
    assert "Frw 50,000" in (o.candidate.description.value or "")


def test_robots_files_allow_our_paths() -> None:
    hec = (REAL / "hec_robots.txt").read_text("utf-8")
    shell = (REAL / "internship_robots.txt").read_text("utf-8")
    bodies = {
        "https://www.hec.gov.rw/robots.txt": (200, hec),
        "https://internship.rw/robots.txt": (200, shell),  # an HTML app shell, no rules
        "https://mcfsprecruitment.ur.ac.rw/robots.txt": (404, ""),
        "https://lmis.ippis.rw/robots.txt": (404, ""),
    }
    policy = RobotsPolicy(UA, lambda url: bodies[url])
    assert policy.allowed("https://www.hec.gov.rw/updates/scholarships")
    assert policy.allowed(
        "https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/2026_COMMONWEALTH_SCHOLARSHIPS.pdf"
    )
    assert not policy.allowed("https://www.hec.gov.rw/typo3temp/x")
    assert policy.allowed("https://internship.rw/")
    assert policy.allowed("https://mcfsprecruitment.ur.ac.rw/")
    assert policy.allowed(
        "https://lmis.ippis.rw/programme/national-professional-internship-programme/x/"
    )


def test_snapshots_carry_no_live_tokens() -> None:
    lmis = (REAL / "lmis_internship_programme.html").read_text("utf-8")
    for m in re.finditer(r"var csrf = '([^']*)'", lmis):
        assert m.group(1) == "REDACTED"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Applications ran 23 Jul to 25 Aug 2026.", "25 Aug 2026"),
        ("Applications ran until 12 Oct 2026.", "12 Oct 2026"),
        ("Applications close on 5 January 2027", "5 January 2027"),
        ("Deadline: 31 January 2027", "31 January 2027"),
    ],
)
def test_application_window_deadline(text: str, expected: str) -> None:
    hit = find_labeled(text, "deadline")
    assert hit is not None
    assert hit[0] == expected


def test_relevance_hint_validated(tmp_path: Path) -> None:
    base = (
        '[[source]]\nid="x"\nname="x"\nkind="html"\nurl="https://www.x.gov.rw/p"\n'
        'organization="X"\nofficial_domains=["x.gov.rw"]\norganization_identity="X"\n'
        "last_manual_verification=2026-12-01\n"
    )
    p = tmp_path / "s.toml"
    p.write_text(base + 'rwanda_relevance_evidence="e"\nrelevance_hint="somewhere"\n')
    with pytest.raises(RegistryError, match="relevance_hint"):
        load_registry(p)
    p.write_text(base + 'rwanda_relevance_evidence="e"\nrelevance_hint="rwanda_based"\n')
    assert load_registry(p)["x"].relevance_hint == "rwanda_based"
