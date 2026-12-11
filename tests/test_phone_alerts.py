"""Phone alerts: off by default, each alert sent once, public listing details only."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.alerts import Alert, AlertKind
from opportunity_atlas.cli import main
from opportunity_atlas.notify import (
    MAX_PER_RUN,
    PhoneAlertError,
    check_server,
    check_topic,
    message_for,
    new_topic,
    push_alerts,
)
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "phone-token"
DEMO_CV = (ROOT / "demo/cv/demo_cv.txt").read_bytes()


def _alert(i: int, kind: AlertKind = AlertKind.NEW_MATCH) -> Alert:
    return Alert(
        kind=kind,
        opportunity_id=f"o{i}",
        title=f"Listing {i}",
        organization="Org",
        deadline=date(2027, 1, 10),
        days_left=2,
        score=90,
        headline="2 days left" if kind is AlertKind.DEADLINE_URGENT else "New match",
    )


class Recorder:
    def __init__(self, fail_after: int | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_after = fail_after

    def __call__(self, url: str, payload: dict[str, Any]) -> None:
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise PhoneAlertError("down")
        self.calls.append((url, payload))


def test_topic_is_long_random_and_valid() -> None:
    a, b = new_topic(), new_topic()
    assert a != b
    assert check_topic(a) == a
    assert len(a) >= 20
    with pytest.raises(ValueError, match="topic"):
        check_topic("short")
    with pytest.raises(ValueError, match="topic"):
        check_topic("has/slash-and-more-chars")


def test_server_must_be_https() -> None:
    assert check_server("https://ntfy.sh/") == "https://ntfy.sh"
    with pytest.raises(ValueError, match="https"):
        check_server("http://ntfy.sh")


def test_urgent_is_loud_and_links_only_https() -> None:
    m = message_for(_alert(1, AlertKind.DEADLINE_URGENT), "https://example.org/apply")
    assert m.priority == 5
    assert m.title == "2 days left: Listing 1"
    assert m.click == "https://example.org/apply"
    assert "10 Jan 2027" in m.body
    assert message_for(_alert(1), "http://example.org").click is None
    assert message_for(_alert(1), None).priority == 3


def test_each_alert_is_sent_once() -> None:
    post = Recorder()
    alerts = [_alert(1), _alert(2)]
    sent = push_alerts(alerts, {("o1", "new_match")}, {}, "https://ntfy.sh", new_topic(), post)
    assert sent == [("o2", "new_match")]
    assert len(post.calls) == 1
    assert post.calls[0][1]["title"] == "New match: Listing 2"


def test_a_flood_becomes_one_summary() -> None:
    post = Recorder()
    alerts = [_alert(i) for i in range(MAX_PER_RUN + 5)]
    sent = push_alerts(alerts, set(), {}, "https://ntfy.sh", new_topic(), post)
    assert len(sent) == MAX_PER_RUN + 5
    assert len(post.calls) == MAX_PER_RUN + 1
    assert post.calls[-1][1]["title"] == "5 more BackToIt alerts"


def test_failure_keeps_what_was_sent() -> None:
    with pytest.raises(PhoneAlertError):
        push_alerts([_alert(1)], set(), {}, "https://ntfy.sh", new_topic(), Recorder(0))
    sent = push_alerts(
        [_alert(1), _alert(2)], set(), {}, "https://ntfy.sh", new_topic(), Recorder(1)
    )
    assert sent == [("o1", "new_match")]


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("phone") / "phone.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


@pytest.fixture
def setup(db: Path) -> tuple[TestClient, Recorder]:
    repo = SQLiteRepository(db)
    repo.forget_cv()
    for table in ("alert_marks", "alert_pushes", "phone_alerts"):
        repo.conn.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
    repo.conn.commit()
    repo.close()
    post = Recorder()
    c = TestClient(create_app(db, csrf_token=TOKEN, phone_poster=post))
    c.post(
        "/dashboard/cv",
        data={"csrf": TOKEN},
        files={"file": ("demo_cv.txt", DEMO_CV, "text/plain")},
    )
    c.post(
        "/dashboard/profile",
        data={"csrf": TOKEN, "degree_level": "bachelor", "citizenships": "RW", "skill": "Python"},
    )
    return c, post


def test_off_until_turned_on(setup: tuple[TestClient, Recorder]) -> None:
    c, post = setup
    page = c.get("/dashboard").text
    assert "Turn on phone alerts" in page
    r = c.post("/dashboard/phone/send", data={"csrf": TOKEN}, follow_redirects=False)
    assert "phone_nothing" in r.headers["location"]
    assert post.calls == []


def test_turn_on_test_send_and_off(setup: tuple[TestClient, Recorder], db: Path) -> None:
    c, post = setup
    assert c.post("/dashboard/phone/on", data={"csrf": "bad"}).status_code == 403
    c.post("/dashboard/phone/on", data={"csrf": TOKEN})
    repo = SQLiteRepository(db)
    settings = repo.phone_settings()
    repo.close()
    assert settings is not None
    server, topic, enabled = settings
    assert enabled
    assert server == "https://ntfy.sh"
    assert topic in c.get("/dashboard").text

    c.post("/dashboard/phone/test", data={"csrf": TOKEN})
    assert post.calls[-1][1]["title"] == "BackToIt phone alerts are on"
    assert post.calls[-1][1]["topic"] == topic

    before = len(post.calls)
    r = c.post("/dashboard/phone/send", data={"csrf": TOKEN}, follow_redirects=False)
    assert "phone_sent" in r.headers["location"]
    sent = post.calls[before:]
    assert sent
    blob = json.dumps([p for _, p in sent])
    for private in ("AMANI", "amani.demo", "788 000 111", "Kigali, Rwanda |"):
        assert private not in blob  # the CV never leaves the computer

    r = c.post("/dashboard/phone/send", data={"csrf": TOKEN}, follow_redirects=False)
    assert "phone_nothing" in r.headers["location"]  # nothing twice

    c.post("/dashboard/phone/off", data={"csrf": TOKEN})
    repo = SQLiteRepository(db)
    settings = repo.phone_settings()
    repo.close()
    assert settings is not None
    assert settings[1] == topic  # the same topic comes back when turned on again
    assert not settings[2]


def test_unreachable_service_is_explained(db: Path, setup: tuple[TestClient, Recorder]) -> None:
    c, _ = setup
    c.post("/dashboard/phone/on", data={"csrf": TOKEN})
    down = TestClient(create_app(db, csrf_token=TOKEN, phone_poster=Recorder(0)))
    r = down.post("/dashboard/phone/test", data={"csrf": TOKEN}, follow_redirects=False)
    assert "phone_failed" in r.headers["location"]
    assert "Could not reach the push service" in down.get("/dashboard?msg=phone_failed").text


def test_cli_push_needs_phone_alerts_on(
    setup: tuple[TestClient, Recorder],
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(db))
    assert main(["alerts", "--push"]) == 1
    assert "Phone alerts are off" in capsys.readouterr().err


def test_fonts_are_self_hosted(setup: tuple[TestClient, Recorder]) -> None:
    c, _ = setup
    r = c.get("/fonts/plex-mono-500.woff2")
    assert r.status_code == 200
    assert r.headers["content-type"] == "font/woff2"
    assert r.content[:4] == b"wOF2"
    assert "max-age" in r.headers["cache-control"]
    assert c.get("/fonts/../app.py").status_code == 404
    assert c.get("/fonts/other.woff2").status_code == 404
    assert "font-src 'self'" in r.headers["content-security-policy"]
    assert "/fonts/manrope-var.woff2" in c.get("/review/static.css").text
