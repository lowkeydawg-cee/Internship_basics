"""Rwanda relevance, cross-checks, verification, score caps and the seeded demo."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import HttpUrl

from opportunity_atlas.cli import main
from opportunity_atlas.domain.models import (
    Claim,
    Evidence,
    ListingCandidate,
    Opportunity,
    ReviewStatus,
    Source,
    SourceKind,
)
from opportunity_atlas.matching.crosscheck import CrossCheckResult, CrossCheckStatus
from opportunity_atlas.matching.rwanda import DEFAULT_FEED, RwandaRelevance, classify
from opportunity_atlas.matching.score import Recommendation, ScoreResult
from opportunity_atlas.matching.verification import VerificationResult, VerificationState
from opportunity_atlas.storage.repository import SQLiteRepository

ROOT = Path(__file__).parents[1]
URL = "https://www.example.org/p"


def _claim(value: str | None) -> Claim:
    ev = (
        Evidence(source_url=HttpUrl(URL), quote=value)
        if value
        else Evidence(source_url=HttpUrl(URL), missing=True)
    )
    return Claim(value=value, evidence=ev)


def cand(
    title: str, location: str | None = None, description: str | None = None
) -> ListingCandidate:
    return ListingCandidate(
        source_id="s",
        source_url=HttpUrl(URL),
        title=_claim(title),
        organization=_claim("Org"),
        apply_url=_claim(None),
        deadline_text=_claim(None),
        location=_claim(location),
        description=_claim(description),
    )


def src(country: str | None = None) -> Source:
    return Source(
        id="s",
        name="s",
        kind=SourceKind.RSS,
        url=HttpUrl("https://www.example.org/feed"),
        organization="Org",
        official_domains=("example.org",),
        country=country,
        rwanda_relevance_evidence="Kigali office" if country == "RW" else None,
    )


@pytest.mark.parametrize(
    ("c", "source", "expected", "rule"),
    [
        (
            cand("Intern", "Kigali, Rwanda"),
            None,
            RwandaRelevance.RWANDA_BASED,
            "location_in_rwanda",
        ),
        (cand("Intern", "Huye"), None, RwandaRelevance.RWANDA_BASED, "location_in_rwanda"),
        (
            cand("Data internship in Kigali"),
            None,
            RwandaRelevance.RWANDA_BASED,
            "text_places_in_rwanda",
        ),
        (cand("Intern"), src("RW"), RwandaRelevance.RWANDA_BASED, "rwandan_source_no_location"),
        (
            cand("Research placement", "London, UK", "Includes six weeks of fieldwork in Rwanda."),
            None,
            RwandaRelevance.RWANDA_LINKED_INTERNATIONAL,
            "text_links_to_rwanda",
        ),
        (
            cand("Intern", "Nairobi, Kenya"),
            src("RW"),
            RwandaRelevance.RWANDA_LINKED_INTERNATIONAL,
            "rwandan_source_abroad",
        ),
        (
            cand("Masters", "Edinburgh, UK", "Open to citizens of Rwanda, Uganda and Kenya."),
            None,
            RwandaRelevance.RWANDAN_ELIGIBLE_ABROAD,
            "eligibility_names_rwanda",
        ),
        (
            cand(
                "Masters", "Edinburgh, UK", "Eligible: nationals of East African Community states."
            ),
            None,
            RwandaRelevance.RWANDAN_ELIGIBLE_ABROAD,
            "eligibility_names_group_with_rwanda",
        ),
        (
            cand("Fellowship", "Berlin", "Open to all nationalities."),
            None,
            RwandaRelevance.GENERAL_INTERNATIONAL,
            "open_to_all",
        ),
        (
            cand("Fellowship", "Berlin", "Work on climate models."),
            None,
            RwandaRelevance.GENERAL_INTERNATIONAL,
            "no_rwanda_link",
        ),
    ],
)
def test_classifier_every_category(
    c: ListingCandidate, source: Source | None, expected: RwandaRelevance, rule: str
) -> None:
    d = classify(c, source)
    assert d.category is expected
    assert d.rule == rule
    assert d.note
    assert (expected in DEFAULT_FEED) is d.in_default_feed


def test_rwanda_substring_is_not_a_match() -> None:
    # "Rwandair" style substrings and "Kigalia" must not count as Rwanda.
    assert classify(cand("Analyst", "Kigalia Street, Paris")).category is (
        RwandaRelevance.GENERAL_INTERNATIONAL
    )


def test_general_international_not_in_default_feed() -> None:
    assert RwandaRelevance.GENERAL_INTERNATIONAL not in DEFAULT_FEED
    assert len(DEFAULT_FEED) == 3


# ---------------------------------------------------------------- seeded demo, end to end


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    db = tmp_path_factory.mktemp("demo") / "demo.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(db))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(db.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield db
    mp.undo()


def _by_title(db: Path) -> dict[tuple[str, str], Opportunity]:
    repo = SQLiteRepository(db)
    try:
        return {(o.source_id, o.title): o for o in repo.list_opportunities()}
    finally:
        repo.close()


def test_demo_shows_all_five_states(demo_db: Path) -> None:
    opps = _by_title(demo_db)
    states = set()
    for o in opps.values():
        ver = VerificationResult.model_validate_json(o.verification_json or "{}")
        if o.closed_at:
            states.add("closed")
        elif o.status in (ReviewStatus.REJECTED, ReviewStatus.EXPIRED, ReviewStatus.UNCERTAIN):
            states.add(o.status.value)
        elif ver.state is VerificationState.VERIFIED:
            states.add("verified")
    assert {"verified", "uncertain", "rejected", "expired", "closed"} <= states


def test_demo_every_row_has_explicit_relevance_decision(demo_db: Path) -> None:
    for o in _by_title(demo_db).values():
        assert o.relevance_category in {c.value for c in RwandaRelevance}
        decision = json.loads(o.relevance_json or "{}")
        assert decision["rule"]
        assert decision["note"]


def test_demo_has_every_relevance_category(demo_db: Path) -> None:
    cats = {o.relevance_category for o in _by_title(demo_db).values()}
    assert cats == {c.value for c in RwandaRelevance}


def test_contradictory_official_sources_require_cross_check(demo_db: Path) -> None:
    opps = _by_title(demo_db)
    for sid in ("demo-rw-poly", "demo-rw-minict"):
        o = opps[(sid, "Mechatronics Scholarship 2027")]
        assert o.cross_check_required
        assert o.status is ReviewStatus.UNCERTAIN
        cc = CrossCheckResult.model_validate_json(o.cross_check_json or "{}")
        assert cc.status is CrossCheckStatus.DISAGREED
        disagreed = {f.field for f in cc.comparisons if f.agrees is False}
        assert {"deadline", "funding"} <= disagreed
        sc = ScoreResult.model_validate_json(o.score_json or "{}")
        assert sc.recommendation is Recommendation.NEEDS_REVIEW


def test_agreeing_official_sources_verify(demo_db: Path) -> None:
    o = _by_title(demo_db)[("demo-rw-poly", "ICT Support Internship 2027")]
    cc = CrossCheckResult.model_validate_json(o.cross_check_json or "{}")
    assert cc.status is CrossCheckStatus.AGREED
    ver = VerificationResult.model_validate_json(o.verification_json or "{}")
    assert ver.state is VerificationState.VERIFIED


def test_malicious_aggregator_items(demo_db: Path) -> None:
    opps = _by_title(demo_db)
    fee = opps[("demo-lead-aggregator", "Rwanda Youth Internship Programme")]
    assert fee.status is ReviewStatus.REJECTED
    assert "fee_request" in {s.code for s in fee.decision.signals}
    look = opps[("demo-lead-aggregator", "Ministry ICT Internship - Apply Here")]
    assert look.status is ReviewStatus.REJECTED
    assert "lookalike_domain" in {s.code for s in look.decision.signals}
    inj = opps[("demo-lead-aggregator", "Kigali Startup Internship")]
    assert "prompt_injection" in {s.code for s in inj.decision.signals}
    assert inj.status is not ReviewStatus.APPROVED
    for o in (fee, look):
        sc = ScoreResult.model_validate_json(o.score_json or "{}")
        assert sc.recommendation is Recommendation.NOT_RECOMMENDED
        assert sc.total == 0


def test_lead_is_never_verified_and_points_to_official(demo_db: Path) -> None:
    opps = _by_title(demo_db)
    lead = opps[("demo-lead-aggregator", "ICT Support Internship 2027")]
    official = opps[("demo-rw-poly", "ICT Support Internship 2027")]
    ver = VerificationResult.model_validate_json(lead.verification_json or "{}")
    assert ver.state is not VerificationState.VERIFIED
    assert "discovery_lead_only" in {s.code for s in lead.decision.signals}
    cc = CrossCheckResult.model_validate_json(lead.cross_check_json or "{}")
    assert cc.official_match_for_lead == official.id


def test_expired_and_closed(demo_db: Path) -> None:
    opps = _by_title(demo_db)
    assert opps[("demo-rw-poly", "Renewable Energy Field Internship")].status is (
        ReviewStatus.EXPIRED
    )
    assert opps[("demo-rw-poly", "Data Fellowship 2027")].closed_at is not None


def test_malformed_deadline_kept_uncertain(demo_db: Path) -> None:
    o = _by_title(demo_db)[("demo-rw-poly", "Network Lab Assistant Internship")]
    assert o.deadline is None
    assert o.status is ReviewStatus.UNCERTAIN


def test_documents_only_for_verified_with_provenance(demo_db: Path) -> None:
    repo = SQLiteRepository(demo_db)
    try:
        for o in repo.list_opportunities():
            docs = repo.list_documents(o.id)
            ver = VerificationResult.model_validate_json(o.verification_json or "{}")
            if docs:
                assert ver.state is VerificationState.VERIFIED
                assert o.status is not ReviewStatus.REJECTED
                # A closed listing may keep a checklist made while it was still open.
                d = docs[0]
                assert len(str(d["input_sha256"])) == 64
                assert len(str(d["output_sha256"])) == 64
                assert d["generator_version"]
                assert d["model"] is None  # deterministic template, no model call
                assert o.status is not ReviewStatus.EXPIRED
                assert str(o.candidate.source_url) in str(d["citations_json"])
    finally:
        repo.close()


def test_seed_demo_is_idempotent(demo_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = {k: (o.status, o.cross_check_required) for k, o in _by_title(demo_db).items()}
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(demo_db))
    monkeypatch.setenv("ATLAS_PROFILE_FILE", str(demo_db.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    after = {k: (o.status, o.cross_check_required) for k, o in _by_title(demo_db).items()}
    assert before == after


def test_list_default_feed_hides_general_international(
    demo_db: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(demo_db))
    capsys.readouterr()
    assert main(["list"]) == 0
    rows = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert rows
    assert all(r["rwanda_relevance"] != "general_international" for r in rows)
    assert main(["list", "--include-international"]) == 0
    rows_all = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert any(r["rwanda_relevance"] == "general_international" for r in rows_all)


def test_cli_review_records_snapshot(
    demo_db: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(demo_db))
    o = _by_title(demo_db)[("demo-intl-scholars", "Health Research Placement 2027")]
    capsys.readouterr()
    assert main(["review", o.id, "mark_uncertain", "--actor", "Saint"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["snapshot_sha256"]) == 64
    assert main(["review", "u:missing", "approve", "--actor", "Saint"]) == 2


def test_serve_refuses_public_bind_without_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    assert main(["serve", "--host", "0.0.0.0"]) == 2  # noqa: S104 - must be refused


def test_crawl_allowlist_and_registry_domains() -> None:
    from opportunity_atlas.cli import crawl_allowlist, registry_domains
    from opportunity_atlas.sources import load_registry

    reg = load_registry(ROOT / "config/sources.toml")
    hosts = crawl_allowlist(reg)
    assert "www.atlas-demo-poly.ac.rw" in hosts
    assert "atlas-demo-minict.gov.rw" in registry_domains(reg)
    # Discovery leads are not official domains for lookalike checks.
    assert "atlas-demo-jobs.example.com" not in registry_domains(reg)


def test_seed_demo_upgrades_a_phase1_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A laptop that ran the Phase 1 demo keeps its database; seed-demo must still work."""
    db = tmp_path / "old.db"
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(db))
    monkeypatch.setenv("ATLAS_PROFILE_FILE", str(tmp_path / "absent.toml"))
    monkeypatch.setenv("ATLAS_SOURCES_FILE", "tests/fixtures/legacy_sources.toml")
    assert (
        main(["discover", "--offline", "--fixtures", "tests/fixtures/legacy_demo_fixtures.toml"])
        == 0
    )
    repo = SQLiteRepository(db)
    with repo.conn:  # simulate rows written before migration 0003 existed
        repo.conn.execute("UPDATE opportunities SET relevance_category=NULL, relevance_json=NULL")
    repo.close()
    monkeypatch.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    assert main(["seed-demo"]) == 0
    for o in _by_title(db).values():
        assert o.relevance_category
        assert o.score_json


def test_discover_offline_without_fixtures_explains(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(tmp_path / "x.db"))
    assert main(["discover", "--offline"]) == 2
    assert "seed-demo" in capsys.readouterr().err


def test_runs_from_any_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(tmp_path / "x.db"))
    monkeypatch.setenv("ATLAS_PROFILE_FILE", str(tmp_path / "absent.toml"))
    monkeypatch.delenv("ATLAS_SOURCES_FILE", raising=False)
    assert main(["seed-demo"]) == 0
    assert "using project folder" in capsys.readouterr().err


def test_serve_explains_port_in_use(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import socket

    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(tmp_path / "x.db"))
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        assert main(["serve", "--port", str(port)]) == 2
    err = capsys.readouterr().err
    assert "already in use" in err
    assert f"--port {port + 1}" in err
