import sqlite3
from pathlib import Path

import pytest
from conftest import FIXTURES, HTML_URL, RSS_URL, TODAY

from opportunity_atlas.cli import FixtureFetcher, main
from opportunity_atlas.domain.models import CrawlRunStatus, ReviewStatus, Source
from opportunity_atlas.net.http import FetchError, FetchResult
from opportunity_atlas.pipeline.discover import run_discovery
from opportunity_atlas.storage import migrate
from opportunity_atlas.storage.repository import SQLiteRepository

FETCHER = FixtureFetcher(
    {RSS_URL: FIXTURES / "rss/example_univ_feed.xml", HTML_URL: FIXTURES / "html/acme_careers.html"}
)


def statuses(repo: SQLiteRepository) -> dict[str, ReviewStatus]:
    return {o.title: o.status for o in repo.list_opportunities()}


def test_rss_end_to_end(rss_source: Source, repo: SQLiteRepository) -> None:
    run = run_discovery(rss_source, FETCHER, repo, TODAY)
    assert run.status is CrawlRunStatus.SUCCEEDED
    assert (run.fetched, run.created, run.updated) == (7, 6, 1)
    s = statuses(repo)
    assert (
        s["Undergraduate Research Internship in Climate Data (Summer 2027)"]
        is ReviewStatus.NEEDS_REVIEW
    )
    assert s["First-Generation Student Scholarship 2026"] is ReviewStatus.EXPIRED
    assert s["Guaranteed Global Scholarship"] is ReviewStatus.REJECTED
    assert s["Engineering Bursary"] is ReviewStatus.UNCERTAIN  # ambiguous date
    assert s["Data Science Fellowship"] is ReviewStatus.UNCERTAIN  # prompt injection
    assert s["Community Leadership Award"] is ReviewStatus.UNCERTAIN  # missing evidence
    assert ReviewStatus.APPROVED not in s.values()


def test_html_end_to_end(html_source: Source, repo: SQLiteRepository) -> None:
    run_discovery(html_source, FETCHER, repo, TODAY)
    s = statuses(repo)
    assert s["Robotics Software Intern (Summer 2027)"] is ReviewStatus.NEEDS_REVIEW
    assert s["Hardware Test Intern"] is ReviewStatus.UNCERTAIN  # no deadline
    assert s["Remote Data Entry Intern - Immediate Start"] is ReviewStatus.REJECTED
    assert s["Mechanical Design Intern"] is ReviewStatus.REJECTED  # lookalike domain


def test_rerun_is_idempotent(rss_source: Source, repo: SQLiteRepository) -> None:
    first = run_discovery(rss_source, FETCHER, repo, TODAY)
    before = repo.list_opportunities()
    second = run_discovery(rss_source, FETCHER, repo, TODAY)
    after = repo.list_opportunities()
    assert len(before) == len(after) == 6
    assert second.created == 0
    assert second.updated == 7
    assert {o.first_seen_run_id for o in after} == {first.id}
    assert {o.last_seen_run_id for o in after} == {second.id}


def test_human_approval_survives_recrawl(rss_source: Source, repo: SQLiteRepository) -> None:
    run_discovery(rss_source, FETCHER, repo, TODAY)
    target = next(o for o in repo.list_opportunities() if o.status is ReviewStatus.NEEDS_REVIEW)
    repo.record_review(target.id, "approve", "saint", "looks right")
    run_discovery(rss_source, FETCHER, repo, TODAY)
    assert repo.get_by_fingerprint(target.fingerprint).status is ReviewStatus.APPROVED  # type: ignore[union-attr]


def test_cannot_approve_policy_rejected(rss_source: Source, repo: SQLiteRepository) -> None:
    run_discovery(rss_source, FETCHER, repo, TODAY)
    bad = next(o for o in repo.list_opportunities() if o.status is ReviewStatus.REJECTED)
    with pytest.raises(ValueError, match="cannot be approved"):
        repo.record_review(bad.id, "approve", "saint", None)


def test_fetch_failure_is_recorded_and_recoverable(
    rss_source: Source, repo: SQLiteRepository
) -> None:
    class Down:
        def get(self, url: str, min_interval: float = 0, max_bytes: int = 0) -> FetchResult:
            raise FetchError("connection refused")

    run = run_discovery(rss_source, Down(), repo, TODAY)
    assert run.status is CrawlRunStatus.FAILED
    assert "connection refused" in (run.error or "")
    stored = repo.get_run(run.id)
    assert stored is not None
    assert stored.status is CrawlRunStatus.FAILED
    assert run_discovery(rss_source, FETCHER, repo, TODAY).status is CrawlRunStatus.SUCCEEDED


def test_malformed_feed_fails_run_not_process(rss_source: Source, repo: SQLiteRepository) -> None:
    bad = FixtureFetcher({RSS_URL: FIXTURES / "rss/malformed.xml"})
    assert run_discovery(rss_source, bad, repo, TODAY).status is CrawlRunStatus.FAILED


def test_migrations_reversible() -> None:
    conn = sqlite3.connect(":memory:")
    both = [
        "0001_init",
        "0002_eligibility_and_closing",
        "0003_rwanda_trust_review",
        "0004_cv_dashboard",
        "0005_source_health",
        "0006_app_state",
        "0007_alerts",
        "0008_phone_alerts",
        "0009_applications",
        "0010_mail_findings",
        "0011_drafts",
        "0012_pack_and_recommenders",
    ]
    assert migrate.upgrade(conn) == both
    assert migrate.upgrade(conn) == []

    def tables() -> set[str]:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    assert {"source_health", "alert_marks", "app_state", "phone_alerts", "applications"} <= tables()
    assert migrate.downgrade(conn) == ["0012_pack_and_recommenders"]
    assert "recommenders" not in tables()
    assert migrate.downgrade(conn) == ["0011_drafts"]
    assert "drafts" not in tables()
    assert "mail_findings" in tables()
    assert migrate.downgrade(conn) == ["0010_mail_findings"]
    assert "mail_findings" not in tables()
    assert migrate.downgrade(conn) == ["0009_applications"]
    assert "applications" not in tables()
    assert migrate.downgrade(conn) == ["0008_phone_alerts"]
    assert "phone_alerts" not in tables()
    assert migrate.downgrade(conn) == ["0007_alerts"]
    assert "alert_marks" not in tables()
    assert migrate.downgrade(conn) == ["0006_app_state"]
    assert "app_state" not in tables()
    assert "source_health" in tables()
    assert migrate.downgrade(conn) == ["0005_source_health"]
    assert "source_health" not in tables()
    assert "cv_uploads" in tables()
    assert migrate.downgrade(conn) == ["0004_cv_dashboard"]
    assert "cv_uploads" not in tables()

    def cols() -> set[str]:
        return {r[1] for r in conn.execute("PRAGMA table_info(opportunities)")}

    assert {"eligibility_json", "missing_runs", "closed_at", "relevance_category"} <= cols()
    assert migrate.downgrade(conn) == ["0003_rwanda_trust_review"]
    assert "relevance_category" not in cols()
    assert "closed_at" in cols()
    assert migrate.downgrade(conn) == ["0002_eligibility_and_closing"]
    assert "closed_at" not in cols()
    assert "title" in cols()
    assert migrate.downgrade(conn) == ["0001_init"]
    assert tables() == {"schema_migrations"}
    assert migrate.upgrade(conn) == both


def test_cli_offline_demo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = Path(__file__).parents[1]
    monkeypatch.chdir(root)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(tmp_path / "a.db"))
    monkeypatch.setenv("ATLAS_SOURCES_FILE", "tests/fixtures/legacy_sources.toml")
    monkeypatch.setenv("ATLAS_PROFILE_FILE", str(tmp_path / "none.toml"))
    assert (
        main(["discover", "--offline", "--fixtures", "tests/fixtures/legacy_demo_fixtures.toml"])
        == 0
    )
    assert (
        main(["discover", "--offline", "--fixtures", "tests/fixtures/legacy_demo_fixtures.toml"])
        == 0
    )  # idempotent re-run
    capsys.readouterr()
    assert main(["list", "--include-international"]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 17


def test_renumbered_migrations_are_recognised_not_redone() -> None:
    # A database built with the earlier numbering (alerts as 0006, phone alerts as 0007).
    conn = sqlite3.connect(":memory:")
    migrate.upgrade(conn)
    conn.execute("DROP TABLE app_state")
    conn.execute("DELETE FROM schema_migrations WHERE version = '0006_app_state'")
    conn.execute(
        "UPDATE schema_migrations SET version = '0006_alerts' WHERE version = '0007_alerts'"
    )
    conn.execute(
        "UPDATE schema_migrations SET version = '0007_phone_alerts' "
        "WHERE version = '0008_phone_alerts'"
    )
    conn.commit()
    assert migrate.upgrade(conn) == ["0006_app_state"]  # alerts tables are not created twice
    assert "0007_alerts" in migrate.applied(conn)
    assert "0008_phone_alerts" in migrate.applied(conn)
    assert "0006_alerts" not in migrate.applied(conn)
