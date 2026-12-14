"""Learn from replies: counts only your own tracker, says so when there is too little."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.applications import Application
from opportunity_atlas.cli import main
from opportunity_atlas.domain.models import Opportunity
from opportunity_atlas.domain.profile import CandidateProfile
from opportunity_atlas.matching.cv_match import match_all
from opportunity_atlas.matching.outcomes import BONUS, learn
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "test-token"
ICT = "u:eb28fa94de8528024f8b006ad361d672"
TODAY = date(2026, 12, 13)


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("outcomes") / "o.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


@pytest.fixture(scope="module")
def base(db: Path) -> Opportunity:
    repo = SQLiteRepository(db)
    o = repo.get(ICT)
    repo.close()
    assert o is not None
    return o


def _copy(o: Opportunity, oid: str, source: str) -> Opportunity:
    return o.model_copy(
        update={"id": oid, "source_id": source, "organization": source, "cross_check_json": None}
    )


def _app(oid: str, status: str, applied: str, replied: str | None = None) -> Application:
    return Application(oid, status, applied, replied, "", applied)


def _history(base: Opportunity) -> tuple[dict[str, Application], dict[str, Opportunity]]:
    """Org A answers 3 of 3; org B answers 0 of 4; one more sent yesterday."""
    opps = {f"a{i}": _copy(base, f"a{i}", "org-a") for i in range(3)}
    opps |= {f"b{i}": _copy(base, f"b{i}", "org-b") for i in range(5)}
    apps = {
        "a0": _app("a0", "interview", "2026-10-01", "2026-10-11"),
        "a1": _app("a1", "rejected", "2026-10-01", "2026-10-05"),
        "a2": _app("a2", "replied", "2026-10-01", "2026-10-21"),
        **{f"b{i}": _app(f"b{i}", "applied", "2026-10-01") for i in range(4)},
        "b4": _app("b4", "applied", "2026-12-12"),
    }
    return apps, opps


def test_counts_groups_and_fair_wait(base: Opportunity) -> None:
    apps, opps = _history(base)
    lessons = learn(apps, opps, TODAY)
    assert (lessons.sent, lessons.answered, lessons.positive) == (7, 3, 1)
    assert lessons.too_early == 1  # sent yesterday: not counted yet
    assert lessons.median_days == 10
    a = next(g for g in lessons.groups if g.key == "org-a")
    b = next(g for g in lessons.groups if g.key == "org-b")
    assert (a.sent, a.answered, a.enough) == (3, 3, True)
    assert (b.sent, b.answered) == (4, 0)
    assert lessons.lift_for(opps["a0"]) is a
    assert lessons.lift_for(opps["b0"]) is None


def test_too_little_data_says_nothing(base: Opportunity) -> None:
    apps, opps = _history(base)
    few = {k: v for k, v in apps.items() if k in ("a0", "a1", "a2", "b0")}
    lessons = learn(few, opps, TODAY)
    assert not lessons.enough
    assert lessons.lift_for(opps["a0"]) is None
    saved = {"a0": _app("a0", "saved", "")}
    assert learn(saved, opps, TODAY).sent == 0


def test_lift_only_raises_and_explains(base: Opportunity) -> None:
    apps, opps = _history(base)
    lessons = learn(apps, opps, TODAY)
    profile = CandidateProfile(profile_version=1)
    pool = [opps["a0"], opps["b0"]]
    plain = {r.opportunity_id: r for r in match_all(pool, profile, TODAY)}
    lifted = {r.opportunity_id: r for r in match_all(pool, profile, TODAY, lessons)}
    assert lifted["b0"] == plain["b0"]  # never pushed down, nothing added
    assert plain["a0"].open
    assert lifted["a0"].lift == BONUS
    step = lifted["a0"].steps[-1]
    assert step.name == "Answers you"
    assert "answered 3 of your 3 applications, usually within 10 days" in step.text
    assert lifted["a0"].score == plain["a0"].score  # the score itself is untouched
    closed = match_all([opps["a1"]], profile, date(2030, 1, 1), lessons)[0]
    assert not closed.open
    assert closed.lift == 0  # closed listings are never lifted


def test_applied_tab_says_not_enough_yet(db: Path) -> None:
    repo = SQLiteRepository(db)
    repo.set_application(ICT, "applied")
    repo.close()
    page = TestClient(create_app(db, csrf_token=TOKEN, show_demo=True)).get("/applications").text
    assert "What answers you" in page
    assert "Not enough data yet" in page
    assert "plus 1 still inside the 14-day fair wait" in page
