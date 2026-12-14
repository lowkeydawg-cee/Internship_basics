"""Skills-gap coach: counts what open listings ask for that your confirmed CV lacks."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.cli import main
from opportunity_atlas.domain.models import Claim, Opportunity
from opportunity_atlas.domain.profile import CandidateProfile, Skill
from opportunity_atlas.matching.skills_gap import VOCAB, skills_report
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "test-token"
ICT = "u:eb28fa94de8528024f8b006ad361d672"


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("skills") / "s.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


def _with(db: Path, description: str, oid: str = ICT) -> Opportunity:
    repo = SQLiteRepository(db)
    o = repo.get(ICT)
    repo.close()
    assert o is not None
    c = o.candidate
    claim = Claim(value=description, evidence=c.title.evidence)
    return o.model_copy(
        update={"id": oid, "candidate": c.model_copy(update={"description": claim})}
    )


PROFILE = CandidateProfile(profile_version=1, skills=(Skill(name="Python", evidence="CV line"),))


def test_gaps_strengths_and_quotes(db: Path) -> None:
    opps = [
        _with(db, "Interns should know Python and Excel.", "a"),
        _with(db, "Strong Excel and SQL skills; Power BI is a plus.", "b"),
    ]
    r = skills_report(opps, PROFILE)
    assert r.listings == 2
    gaps = {g.skill: g for g in r.gaps}
    assert gaps["Excel"].count == 2
    assert {"SQL", "Power BI"} <= set(gaps)
    assert "Python" not in gaps
    assert r.strengths == [("Python", 1)]
    assert r.gaps[0].skill == "Excel"  # most asked first
    for _, _, quote in gaps["Excel"].examples:
        assert "Excel" in quote  # every count carries the listing's own words


def test_no_false_matches_inside_other_words(db: Path) -> None:
    r = skills_report([_with(db, "Excellent communication; a digital mindset.")], PROFILE)
    assert not any(g.skill == "Excel" for g in r.gaps)
    assert not any(g.skill == "Git" for g in r.gaps)


def test_course_links_are_fixed_https_list() -> None:
    assert len({label for label, *_ in VOCAB}) == len(VOCAB)
    for _, _, name, url in VOCAB:
        assert name
        assert url.startswith("https://")


def test_limit_caps_gaps(db: Path) -> None:
    text = "Excel, SQL, Power BI, Linux, Git, JavaScript, statistics and data analysis."
    r = skills_report([_with(db, text)], PROFILE, limit=3)
    assert len(r.gaps) == 3


def test_card_shows_only_with_a_confirmed_cv(db: Path) -> None:
    repo = SQLiteRepository(db)
    repo.forget_cv()
    repo.close()
    client = TestClient(create_app(db, csrf_token=TOKEN, show_demo=True))
    assert "Skills employers keep asking for" not in client.get("/dashboard").text
    cv = (ROOT / "demo/cv/demo_cv.txt").read_bytes()
    client.post("/dashboard/cv", data={"csrf": TOKEN}, files={"file": ("cv.txt", cv, "text/plain")})
    client.post(
        "/dashboard/profile",
        data={"csrf": TOKEN, "degree_level": "bachelor", "citizenships": "RW", "skill": "Python"},
    )
    page = client.get("/dashboard").text
    assert "Skills employers keep asking for" in page
    assert 'rel="noopener noreferrer"' in page
