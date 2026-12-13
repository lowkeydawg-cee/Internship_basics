"""'What to send' packs read from the call's own words, and recommendation letters."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.cli import main
from opportunity_atlas.documents.pack import letter_nudges, pack_for
from opportunity_atlas.documents.requirements import find_requirements, requirements_section
from opportunity_atlas.domain.models import Claim, Opportunity
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "test-token"


def keys(text: str) -> list[str]:
    return [r.key for r in find_requirements(text)]


def test_requirements_with_quotes_counts_and_word_limits() -> None:
    reqs = find_requirements(
        "Applicants must submit a CV, two letters of recommendation and a motivation letter"
        " of maximum 500 words. Attach a copy of your passport and one passport-size photo."
    )
    by = {r.key: r for r in reqs}
    assert set(by) == {"cv", "recommendations", "letter", "id", "photo"}
    assert by["recommendations"].count == 2
    assert by["letter"].word_limit == 500
    assert all(r.quote for r in reqs)


def test_french_and_kinyarwanda_terms() -> None:
    assert keys("Dossier: lettre de motivation, relevés de notes, carte d'identité.") == [
        "letter",
        "transcripts",
        "id",
    ]
    assert "id" in keys("Kopi y'indangamuntu.")


def test_a_photo_alone_is_not_a_passport() -> None:
    assert keys("Send one passport-size photograph.") == ["photo"]


def test_no_cue_means_nothing_is_stored() -> None:
    assert requirements_section("The office is closed on Friday. Visit our website.") is None


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("pack") / "p.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    yield path
    mp.undo()


def _mass(db: Path) -> Opportunity:
    repo = SQLiteRepository(db)
    o = next(x for x in repo.list_opportunities() if "MAURITIUS" in x.title)
    repo.close()
    return o


def test_official_pdf_requirements_are_read_with_evidence(db: Path) -> None:
    o = _mass(db)
    assert o.candidate.requirements is not None
    assert str(o.candidate.requirements.evidence.source_url).endswith(".pdf")
    items = pack_for(o, {"cv"})
    got = {i.req.key for i in items}
    assert {"cv", "letter", "id", "photo", "birth", "medical", "form"} <= got
    assert all(i.source == "announcement" for i in items)
    assert next(i for i in items if i.req.key == "cv").ready


def test_letter_nudges(db: Path) -> None:
    o = _mass(db)
    c = o.candidate
    needs = Claim(value="Two letters of recommendation are required.", evidence=c.title.evidence)
    o2 = o.model_copy(update={"candidate": c.model_copy(update={"description": needs})})
    assert o2.deadline is not None
    soon = date.fromordinal(o2.deadline.toordinal() - 10)
    (n,) = letter_nudges([o2], {o2.id}, [], soon)
    assert (n.needed, n.have, n.days_left, n.urgent) == (2, 0, 10, True)
    recs: list[dict[str, str | None]] = [
        {"opportunity_id": o2.id, "status": "promised"},
        {"opportunity_id": o2.id, "status": "sent"},
    ]
    assert letter_nudges([o2], {o2.id}, recs, soon) == []
    assert letter_nudges([o2], set(), [], soon) == []  # only for listings you track


def test_pack_ticks_and_recommenders_on_screen(db: Path) -> None:
    o = _mass(db)
    repo = SQLiteRepository(db)
    repo.set_application(o.id, "saved")
    repo.close()
    c = TestClient(create_app(db, csrf_token=TOKEN))
    page = c.get(f"/drafts/{o.id}").text
    assert "What to send" in page
    assert "Application letter addressed to the Director General of HEC." in page
    bad = c.post(f"/pack/{o.id}", data={"csrf": "x", "item": "cv"}, follow_redirects=False)
    assert bad.status_code == 403
    nope = c.post(f"/pack/{o.id}", data={"csrf": TOKEN, "item": "rocket"}, follow_redirects=False)
    assert nope.status_code == 400
    ok = c.post(f"/pack/{o.id}", data={"csrf": TOKEN, "item": "cv"}, follow_redirects=False)
    assert ok.status_code == 303
    assert "Documents: 1 of" in c.get("/applications").text
    added = c.post(
        "/recommenders",
        data={"csrf": TOKEN, "name": "Dr. Example", "role": "lecturer", "opportunity_id": o.id},
        follow_redirects=False,
    )
    assert added.status_code == 303
    repo = SQLiteRepository(db)
    (rec,) = repo.recommenders()
    repo.close()
    assert rec["status"] == "to_ask"
    assert rec["asked_on"] is None
    c.post(
        "/recommenders",
        data={"csrf": TOKEN, "action": "update", "rec_id": str(rec["id"]), "status": "asked"},
    )
    repo = SQLiteRepository(db)
    assert repo.recommenders()[0]["asked_on"] is not None
    repo.close()
    assert "Dr. Example" in c.get("/applications").text
    c.post("/recommenders", data={"csrf": TOKEN, "action": "delete", "rec_id": str(rec["id"])})
    assert "Dr. Example" not in c.get("/applications").text
