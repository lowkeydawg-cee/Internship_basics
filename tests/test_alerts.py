"""Deadline alerts and new matches: computed locally, never sent anywhere."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.alerts import AlertKind, calendar, compute_alerts, digest, worth_tracking
from opportunity_atlas.cli import main
from opportunity_atlas.domain.profile import CandidateProfile, DegreeLevel, Skill
from opportunity_atlas.matching.cv_match import MatchResult, match_all
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "alert-token"
DEMO_CV = (ROOT / "demo/cv/demo_cv.txt").read_bytes()
FELLOWSHIP = "Government Digital Fellowship 2027"  # demo deadline 2027-01-10
PROFILE = CandidateProfile(
    profile_version=1,
    degree_level=DegreeLevel.BACHELOR,
    fields_of_study=("Computer Science",),
    graduation_year=2028,
    citizenships=("RW",),
    skills=(Skill(name="Networking", evidence="CV"), Skill(name="Python", evidence="CV")),
)


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("alerts") / "alerts.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


def _results(db: Path, as_of: date) -> list[MatchResult]:
    repo = SQLiteRepository(db)
    try:
        return match_all(repo.list_opportunities(), PROFILE, as_of)
    finally:
        repo.close()


def test_two_days_before_is_urgent(db: Path) -> None:
    alerts = compute_alerts(_results(db, date(2027, 1, 8)))
    urgent = [a for a in alerts if a.title == FELLOWSHIP and a.kind is AlertKind.DEADLINE_URGENT]
    assert len(urgent) == 1
    assert urgent[0].headline == "2 days left"
    assert alerts[0].kind is AlertKind.DEADLINE_URGENT  # most urgent first


def test_a_week_before_is_soon(db: Path) -> None:
    alerts = compute_alerts(_results(db, date(2027, 1, 4)))
    soon = [a for a in alerts if a.title == FELLOWSHIP and a.kind is AlertKind.DEADLINE_SOON]
    assert soon
    assert soon[0].headline == "6 days left"


def test_deadline_day_and_day_before(db: Path) -> None:
    on_day = compute_alerts(_results(db, date(2027, 1, 10)))
    eve = compute_alerts(_results(db, date(2027, 1, 9)))
    assert any(a.title == FELLOWSHIP and a.headline == "Closes today" for a in on_day)
    assert any(a.title == FELLOWSHIP and a.headline == "Closes tomorrow" for a in eve)


def test_nothing_after_the_deadline(db: Path) -> None:
    alerts = compute_alerts(_results(db, date(2027, 1, 11)))
    assert not any(a.title == FELLOWSHIP for a in alerts)


def test_dismissed_alerts_stay_dismissed(db: Path) -> None:
    results = _results(db, date(2027, 1, 8))
    first = compute_alerts(results)
    marks = {a.mark for a in first}
    assert compute_alerts(results, marks) == []


def test_only_open_rwanda_feed_unblocked_listings_alert(db: Path) -> None:
    results = _results(db, date(2027, 1, 8))
    by_id = {r.opportunity_id: r for r in results}
    for a in compute_alerts(results):
        r = by_id[a.opportunity_id]
        assert worth_tracking(r)
        assert r.open
        assert r.in_default_feed
        assert r.eligibility.outcome.value != "blocked"


def test_digest_is_plain_words() -> None:
    assert "No alerts" in digest([])


def test_calendar_has_two_reminders_per_deadline(db: Path) -> None:
    results = _results(db, date(2026, 12, 7))
    ics = calendar(results, {})
    tracked = [r for r in results if worth_tracking(r) and r.deadline]
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == len(tracked) > 0
    assert ics.count("TRIGGER:-P7D") == len(tracked)
    assert ics.count("TRIGGER:-P2D") == len(tracked)
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert "never applies for you" in ics.replace("\r\n ", "")


def test_calendar_escapes_text(db: Path) -> None:
    r = _results(db, date(2026, 12, 7))[0]
    odd = r.model_copy(update={"title": "A; B, C\\D\nE"})
    ics = calendar([odd], {}).replace("\r\n ", "")
    assert "SUMMARY:Deadline: A\\; B\\, C\\\\D\\nE" in ics


@pytest.fixture
def client(db: Path) -> Iterator[TestClient]:
    repo = SQLiteRepository(db)
    repo.forget_cv()
    repo.conn.execute("DELETE FROM alert_marks")
    repo.conn.commit()
    repo.close()
    c = TestClient(create_app(db, csrf_token=TOKEN))
    c.post(
        "/dashboard/cv",
        data={"csrf": TOKEN},
        files={"file": ("demo_cv.txt", DEMO_CV, "text/plain")},
    )
    c.post(
        "/dashboard/profile",
        data={"csrf": TOKEN, "degree_level": "bachelor", "citizenships": "RW", "skill": "Python"},
    )
    return c


def test_dashboard_shows_alerts_and_calendar_link(client: TestClient) -> None:
    page = client.get("/dashboard").text
    assert 'id="alerts"' in page
    assert "New match" in page
    assert 'href="/dashboard/deadlines.ics"' in page
    assert "never sends emails or messages" in page


def test_mark_all_seen_needs_the_token(client: TestClient) -> None:
    r = client.post("/dashboard/alerts/seen", data={"csrf": "wrong"}, follow_redirects=False)
    assert r.status_code == 403


def test_mark_all_seen_clears_the_list(client: TestClient) -> None:
    assert "New match" in client.get("/dashboard").text
    r = client.post("/dashboard/alerts/seen", data={"csrf": TOKEN}, follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/dashboard").text
    assert "New match" not in page
    assert "You are up to date" in page


def test_dismiss_one_alert(client: TestClient, db: Path) -> None:
    repo = SQLiteRepository(db)
    before = len(repo.alert_marks())
    repo.close()
    page = client.get("/dashboard").text
    oid = page.split('name="opportunity_id" value="', 1)[1].split('"', 1)[0]
    client.post(
        "/dashboard/alerts/seen",
        data={"csrf": TOKEN, "opportunity_id": oid, "kind": "new_match"},
    )
    repo = SQLiteRepository(db)
    try:
        assert repo.alert_marks() - set() >= {(oid, "new_match")}
        assert len(repo.alert_marks()) == before + 1
    finally:
        repo.close()


def test_calendar_download(client: TestClient) -> None:
    r = client.get("/dashboard/deadlines.ics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/calendar")
    assert "attachment" in r.headers["content-disposition"]
    assert "BEGIN:VEVENT" in r.text


def test_cli_alerts_without_profile_explains(
    db: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = SQLiteRepository(db)
    repo.forget_cv()
    repo.close()
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(db))
    assert main(["alerts"]) == 1
    assert "No confirmed profile" in capsys.readouterr().err


def test_cli_alerts_prints_and_writes_calendar(
    client: TestClient,
    db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(db))
    out = tmp_path / "d.ics"
    assert main(["alerts", "--ics", str(out)]) == 0
    text = capsys.readouterr().out
    assert "New match" in text
    assert out.read_text().startswith("BEGIN:VCALENDAR")
