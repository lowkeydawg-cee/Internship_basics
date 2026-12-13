"""Daily runs, "new since your last visit", data freshness, and demo listings kept apart.

No network: the daily command is driven with saved fixtures, and the timer installer
is pointed at a temporary config folder and a fake systemctl.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas import cli
from opportunity_atlas.cli import FixtureFetcher, main
from opportunity_atlas.sources import RegistryError, is_demo, load_registry
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "t"


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("daily") / "demo.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


# --- demo listings kept apart --------------------------------------------------------


def test_demo_sources_are_hidden_by_default_and_shown_on_request(demo_db: Path) -> None:
    client = TestClient(create_app(demo_db, csrf_token=TOKEN))
    hidden = client.get("/review?scope=all&show=all").text
    assert "Atlas Demo" not in hidden.split('id="source-health"')[0]
    assert "fictional demo listing" in hidden
    assert "Show the demo" in hidden
    assert "demo-rw-poly" not in hidden  # not in the health table either
    shown = client.get("/review?scope=all&show=all&demo=1").text
    assert "Atlas Demo" in shown
    assert "Hide demo listings" in shown


def test_dashboard_hides_demo_by_default(demo_db: Path) -> None:
    client = TestClient(create_app(demo_db, csrf_token=TOKEN))
    page = client.get("/dashboard").text
    assert "fictional demo listing" in page
    assert "demo-rw-minict" not in page
    assert "demo-rw-minict" in client.get("/dashboard?demo=1").text
    # Serving with --demo flips the default.
    assert (
        "Hide demo listings"
        in TestClient(create_app(demo_db, show_demo=True)).get("/dashboard").text
    )


def test_fictional_domains_must_use_a_demo_id(tmp_path: Path) -> None:
    reg = tmp_path / "s.toml"
    reg.write_text(
        '[[source]]\nid = "rw-sneaky"\nname = "x"\nkind = "rss"\n'
        'url = "https://www.atlas-demo-x.rw/feed.xml"\norganization = "x"\n'
        'official_domains = ["atlas-demo-x.rw"]\nrole = "discovery_lead"\n',
        "utf-8",
    )
    with pytest.raises(RegistryError, match="must start with 'demo-'"):
        load_registry(reg)
    assert is_demo("demo-rw-poly")
    assert not is_demo("rw-hec-scholarships")


# --- new since your last visit -------------------------------------------------------


def test_new_listings_are_marked_since_the_previous_visit(tmp_path: Path, demo_db: Path) -> None:
    db = tmp_path / "copy.db"
    db.write_bytes(demo_db.read_bytes())
    r = SQLiteRepository(db)
    try:
        first = r.first_seen_times()
        hec = next(o for o in r.list_opportunities() if o.source_id == "rw-hec-scholarships")
        # Pretend one HEC listing was found a day after every other listing.
        older = min(first.values()) - timedelta(days=2)
        r.conn.execute("UPDATE crawl_runs SET started_at = ?", (older.isoformat(),))
        r.conn.execute(
            "INSERT INTO crawl_runs (id, source_id, started_at, status) VALUES ('late', "
            "'rw-hec-scholarships', ?, 'succeeded')",
            ((older + timedelta(days=1)).isoformat(),),
        )
        r.conn.execute(
            "UPDATE opportunities SET first_seen_run_id = 'late' WHERE id = ?", (hec.id,)
        )
        r.conn.commit()
        # The previous visit sits between the two, and the last view was long ago.
        r.set_state("dashboard_last_view", (older + timedelta(hours=12)).isoformat())
        _confirm_profile(r)
    finally:
        r.close()
    client = TestClient(create_app(db, csrf_token=TOKEN))
    page = client.get("/dashboard").text
    assert page.count('data-new="yes"') == 1
    assert 'class="badge new"' in page
    assert "New since your last visit (1)" in page
    # A reload inside the same visit keeps the marks.
    assert client.get("/dashboard").text.count('data-new="yes"') == 1


def _confirm_profile(r: SQLiteRepository) -> None:
    from opportunity_atlas.cv.reader import read_cv

    text = (ROOT / "demo/cv/demo_cv.txt").read_text("utf-8")
    r.save_cv(
        {
            "id": "cv-1",
            "filename": "demo_cv.txt",
            "sha256": "0" * 64,
            "size_bytes": len(text),
            "text": text,
            "reading_json": read_cv(text).model_dump_json(),
        }
    )
    from opportunity_atlas.domain.profile import CandidateProfile

    profile = CandidateProfile.model_validate(
        {
            "profile_version": 1,
            "degree_level": "bachelor",
            "fields_of_study": ["Computer Science"],
            "citizenships": ["RW"],
            "wanted_kinds": ["internship", "scholarship"],
        }
    )
    r.confirm_cv_profile("cv-1", profile.model_dump_json())


# --- data freshness ------------------------------------------------------------------


def test_stale_real_data_is_flagged(tmp_path: Path, demo_db: Path) -> None:
    db = tmp_path / "stale.db"
    db.write_bytes(demo_db.read_bytes())
    r = SQLiteRepository(db)
    try:
        old = (datetime.now(UTC) - timedelta(days=3)).isoformat()
        r.conn.execute("UPDATE crawl_runs SET started_at = ?", (old,))
        r.conn.commit()
    finally:
        r.close()
    page = TestClient(create_app(db, csrf_token=TOKEN)).get("/dashboard").text
    assert "last checked 3 days ago" in page
    assert "backtoit schedule --install" in page


def test_fresh_data_shows_each_real_source_and_no_warning(demo_db: Path) -> None:
    page = TestClient(create_app(demo_db, csrf_token=TOKEN)).get("/dashboard").text
    assert 'id="freshness"' in page
    assert "rw-hec-scholarships" in page
    assert "days ago" not in page


# --- the daily command ---------------------------------------------------------------


def test_daily_checks_real_sources_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import tomllib

    with (ROOT / "config/demo_runs.toml").open("rb") as fh:
        first_run = tomllib.load(fh)["run"][0]
    fixtures = FixtureFetcher.from_mapping(first_run, ROOT)
    asked: list[str] = []

    class Offline:
        def __init__(self, *_: object, **__: object) -> None: ...

        def get(self, url: str, min_interval: float = 0.0, max_bytes: int = 0) -> object:
            asked.append(url)
            return fixtures.get(url, min_interval, max_bytes)

        def close(self) -> None: ...

    monkeypatch.setattr(cli, "PoliteHttpClient", Offline)
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(tmp_path / "d.db"))
    monkeypatch.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    monkeypatch.setenv("ATLAS_PROFILE_FILE", str(tmp_path / "absent.toml"))
    assert main(["daily"]) == 0
    assert asked, "the real sources were checked"
    assert not any("atlas-demo" in u for u in asked)
    assert '"daily"' in capsys.readouterr().out
    r = SQLiteRepository(tmp_path / "d.db")
    try:
        registry = load_registry(ROOT / "config/sources.toml")
        expected = {sid for sid, src in registry.items() if src.enabled and not is_demo(sid)}
        assert {"rw-hec-scholarships", "rw-ur-mcfsp", "rw-national-internship"} <= expected
        assert set(r.last_runs()) == expected
    finally:
        r.close()


# --- the daily timer -----------------------------------------------------------------


def test_schedule_only_prints_unless_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert main(["schedule", "--at", "07:15"]) == 0
    out = capsys.readouterr().out
    assert "OnCalendar=*-*-* 07:15:00" in out
    assert "Persistent=true" in out
    assert "run backtoit daily" in out
    assert "15 07 * * *" in out
    assert not (tmp_path / "systemd").exists()
    assert main(["schedule", "--at", "25:00"]) == 2


def test_schedule_install_and_uninstall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "bin" / "systemctl"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\necho "$@" >> {calls}\n', "utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert main(["schedule", "--install"]) == 0
    units = tmp_path / "cfg/systemd/user"
    assert (units / "backtoit-daily.timer").exists()
    assert "ExecStart=" in (units / "backtoit-daily.service").read_text("utf-8")
    assert "--user enable --now backtoit-daily.timer" in calls.read_text("utf-8")
    web = (units / "backtoit-web.service").read_text("utf-8")
    assert "serve --host 127.0.0.1 --port 8765" in web  # never on the network
    assert "--user enable --now backtoit-web.service" in calls.read_text("utf-8")
    assert main(["schedule", "--uninstall"]) == 0
    assert not (units / "backtoit-daily.timer").exists()
    assert not (units / "backtoit-web.service").exists()
    assert "--user disable --now backtoit-daily.timer" in calls.read_text("utf-8")
    assert "--user disable --now backtoit-web.service" in calls.read_text("utf-8")


def test_snap_uv_path_is_made_stable(monkeypatch: pytest.MonkeyPatch) -> None:
    from opportunity_atlas import cli

    real_exists = Path.exists
    monkeypatch.setattr(
        Path, "exists", lambda self: str(self) == "/snap/bin/uv" or real_exists(self)
    )
    assert cli._stable_uv("/snap/astral-uv/1864/bin/uv") == "/snap/bin/uv"
    assert cli._stable_uv("/home/me/.local/bin/uv") == "/home/me/.local/bin/uv"
    assert cli._stable_uv(None) == "uv"
