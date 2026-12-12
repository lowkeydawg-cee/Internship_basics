"""The application tracker and the Apply button: the student applies, BackToIt keeps track."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.applications import Application
from opportunity_atlas.cli import main
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "test-token"
DEMO_CV = (ROOT / "demo/cv/demo_cv.txt").read_bytes()


def test_waiting_and_follow_up() -> None:
    a = Application("x", "applied", "2026-12-01T09:00:00+00:00", None, "", "2026-12-01")
    assert a.days_waiting(date(2026, 12, 10)) == 9
    assert not a.needs_follow_up(date(2026, 12, 10))
    assert a.needs_follow_up(date(2026, 12, 15))
    replied = Application("x", "replied", "2026-12-01", "2026-12-05", "", "2026-12-05")
    assert replied.days_waiting(date(2026, 12, 30)) is None  # an answer stops the clock


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("apps") / "apps.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


@pytest.fixture
def client(db: Path) -> TestClient:
    repo = SQLiteRepository(db)
    repo.forget_cv()
    repo.conn.execute("DELETE FROM applications")
    repo.conn.commit()
    repo.close()
    c = TestClient(create_app(db, csrf_token=TOKEN))
    c.post("/dashboard/cv", data={"csrf": TOKEN}, files={"file": ("cv.txt", DEMO_CV, "text/plain")})
    c.post(
        "/dashboard/profile",
        data={"csrf": TOKEN, "degree_level": "bachelor", "citizenships": "RW", "skill": "Python"},
    )
    return c


def _first_open_id(page: str) -> str:
    start = page.index('data-id="') + len('data-id="')
    return page[start : page.index('"', start)]


def test_apply_button_opens_the_official_page_safely(client: TestClient) -> None:
    page = client.get("/matches").text
    assert "Apply on the official page" in page
    assert 'target="_blank" rel="noopener noreferrer"' in page
    assert "I applied" in page


def test_track_applied_then_replied(client: TestClient, db: Path) -> None:
    oid = _first_open_id(client.get("/matches").text)
    r = client.post(
        "/applications/mark",
        data={"csrf": TOKEN, "opportunity_id": oid, "status": "applied", "back": "/matches"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/matches#r-" + oid.replace(":", "-")
    page = client.get("/applications").text
    assert "Waiting for a reply" in page
    assert "Waiting 0 days." in page

    client.post(
        "/applications/mark", data={"csrf": TOKEN, "opportunity_id": oid, "status": "replied"}
    )
    page = client.get("/applications").text
    assert "They replied" in page
    repo = SQLiteRepository(db)
    a = repo.applications()[oid]
    repo.close()
    assert a.status == "replied"
    assert a.applied_at  # both dates kept
    assert a.replied_at

    client.post(
        "/applications/mark", data={"csrf": TOKEN, "opportunity_id": oid, "status": "remove"}
    )
    assert "Nothing tracked yet" in client.get("/applications").text


def test_tracker_refuses_bad_input(client: TestClient) -> None:
    oid = _first_open_id(client.get("/matches").text)
    bad = [
        {"csrf": "wrong", "opportunity_id": oid, "status": "applied"},
        {"csrf": TOKEN, "opportunity_id": oid, "status": "hired-by-bot"},
        {"csrf": TOKEN, "opportunity_id": "no-such-listing", "status": "applied"},
    ]
    for data, code in zip(bad, (403, 400, 404), strict=True):
        assert client.post("/applications/mark", data=data).status_code == code
    # An outside address in "back" is never followed.
    r = client.post(
        "/applications/mark",
        data={"csrf": TOKEN, "opportunity_id": oid, "status": "saved", "back": "//evil.example"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/applications"
