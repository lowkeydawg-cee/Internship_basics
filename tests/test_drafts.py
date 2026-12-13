"""Application drafts: only confirmed facts and quoted listing words; you send them."""

from __future__ import annotations

import urllib.parse
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.cli import main
from opportunity_atlas.domain.models import Claim, Opportunity
from opportunity_atlas.domain.profile import CandidateProfile, DegreeLevel, Skill
from opportunity_atlas.drafts import apply_route, build_draft, gmail_compose_url, mailto_url
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "test-token"
ICT = "u:eb28fa94de8528024f8b006ad361d672"  # ICT Support Internship 2027 (demo polytechnic)
POLY = ("atlas-demo-poly.ac.rw",)


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("drafts") / "d.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


def _opp(db: Path, description: str | None = None) -> Opportunity:
    repo = SQLiteRepository(db)
    o = repo.get(ICT)
    repo.close()
    assert o is not None
    if description is None:
        return o
    c = o.candidate
    claim = Claim(value=description, evidence=c.title.evidence)
    return o.model_copy(update={"candidate": c.model_copy(update={"description": claim})})


PROFILE = CandidateProfile(
    profile_version=1,
    degree_level=DegreeLevel.BACHELOR,
    fields_of_study=("Computer Science",),
    graduation_year=2027,
    skills=(
        Skill(name="Python", evidence="CV: Built a Python inventory tool"),
        Skill(name="Excel"),
    ),
)


def test_draft_uses_only_confirmed_facts_and_leaves_gaps(db: Path) -> None:
    o = _opp(db, "We need interns who know Python and Excel and networking.")
    d = build_draft(o, PROFILE, POLY, today=date(2026, 12, 13))
    assert "I am a bachelor's student in Computer Science, expecting to graduate in 2027." in d.body
    assert "The call mentions Python, which my CV shows." in d.body
    assert "Excel" not in d.body  # a skill without CV evidence is never claimed
    assert "networking" not in d.body
    assert len(d.gaps) == 3  # why, a true example, your name
    kinds = {s.kind for s in d.sources}
    assert kinds <= {"listing", "profile", "you", "template"}
    assert all(s.detail for s in d.sources)
    named = build_draft(o, PROFILE, POLY, name="Saint Example", today=date(2026, 12, 13))
    assert named.body.endswith("Kind regards,\nSaint Example")
    assert len(named.gaps) == 2


def test_graduate_and_unknown_degree_wording(db: Path) -> None:
    o = _opp(db)
    grad = PROFILE.model_copy(update={"graduation_year": 2024})
    assert (
        "I hold a bachelor's degree in Computer Science (2024)."
        in build_draft(o, grad, POLY, today=date(2026, 12, 13)).body
    )
    blank = CandidateProfile(profile_version=1)
    assert "[[One line on what you study" in build_draft(o, blank, POLY).body


def test_apply_route_trusts_only_official_addresses(db: Path) -> None:
    ok = apply_route(_opp(db, "Send your CV to careers@atlas-demo-poly.ac.rw by Friday."), POLY)
    assert (ok.how, ok.to, ok.warning) == ("email", "careers@atlas-demo-poly.ac.rw", None)
    assert ok.quote is not None
    assert "careers@atlas-demo-poly.ac.rw" in ok.quote
    odd = apply_route(_opp(db, "Applications should be sent to poly.jobs@gmail.com now."), POLY)
    assert odd.how == "email"
    assert odd.warning is not None
    assert "personal email address" in odd.warning
    # An address that is not where applications go is not offered.
    contact = apply_route(_opp(db, "Questions? info@atlas-demo-poly.ac.rw. Apply online."), POLY)
    assert contact.how == "web"


def test_send_links_open_a_compose_window_only() -> None:
    g = urllib.parse.urlsplit(gmail_compose_url("a@b.org", "Hi & bye", "Line 1\nLine 2"))
    assert (g.scheme, g.netloc, g.path) == ("https", "mail.google.com", "/mail/")
    q = dict(urllib.parse.parse_qsl(g.query))
    assert q == {
        "view": "cm",
        "fs": "1",
        "to": "a@b.org",
        "su": "Hi & bye",
        "body": "Line 1\nLine 2",
    }
    m = mailto_url("a@b.org", "S", "B")
    assert m.startswith("mailto:a@b.org?")


@pytest.fixture
def client(db: Path) -> TestClient:
    repo = SQLiteRepository(db)
    repo.forget_cv()
    repo.delete_draft(ICT)
    repo.close()
    return TestClient(create_app(db, csrf_token=TOKEN, show_demo=True))


def test_draft_page_needs_a_confirmed_cv(client: TestClient) -> None:
    page = client.get(f"/drafts/{ICT}")
    assert page.status_code == 200
    assert "Confirm your CV first" in page.text
    assert client.get("/drafts/u:nope").status_code == 404


def test_gaps_block_sending_until_filled(client: TestClient) -> None:
    cv = (ROOT / "demo/cv/demo_cv.txt").read_bytes()
    client.post("/dashboard/cv", data={"csrf": TOKEN}, files={"file": ("cv.txt", cv, "text/plain")})
    client.post(
        "/dashboard/profile",
        data={"csrf": TOKEN, "degree_level": "bachelor", "citizenships": "RW", "skill": "Python"},
    )
    page = client.get(f"/drafts/{ICT}").text
    assert "Fill these 4 gaps" in page  # why, example, name, and check the degree line
    assert "mail.google.com" not in page
    form = {
        "csrf": TOKEN,
        "action": "save",
        "name": "Saint Example",
        "to": "careers@atlas-demo-poly.ac.rw",
        "subject": "Application: ICT Support Internship 2027",
        "body": "Dear team,\n\nI would like to apply.\n\nKind regards,\nSaint Example",
    }
    assert client.post(f"/drafts/{ICT}", data={**form, "csrf": "bad"}).status_code == 403
    assert client.post(f"/drafts/{ICT}", data={**form, "to": "a@b.org, c@d.org"}).status_code == 400
    saved = client.post(f"/drafts/{ICT}", data=form, follow_redirects=False)
    assert saved.status_code == 303
    page = client.get(f"/drafts/{ICT}").text
    assert "Open in Gmail" in page
    assert "https://mail.google.com/mail/?view=cm" in page
    assert 'value="Saint Example"' in page  # your name is remembered for next time
    client.post(f"/drafts/{ICT}", data={**form, "action": "reset"})
    assert "Fill these 3 gaps" in client.get(f"/drafts/{ICT}").text  # fresh, name kept
