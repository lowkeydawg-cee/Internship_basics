import json

import pytest
from conftest import read
from pydantic import HttpUrl

from opportunity_atlas.adapters.ats import BoardParseError, parse_greenhouse, parse_lever
from opportunity_atlas.domain.models import Source, SourceKind

GH_URL = "https://boards-api.greenhouse.io/v1/boards/atlasdemoacme/jobs?content=true"
LV_URL = "https://api.lever.co/v0/postings/atlasdemolabs?mode=json"


@pytest.fixture
def gh() -> Source:
    return Source(
        id="gh",
        name="Acme GH",
        kind=SourceKind.GREENHOUSE,
        url=HttpUrl(GH_URL),
        organization="Acme Robotics",
        official_domains=("acme-robotics.example.org",),
    )


@pytest.fixture
def lv() -> Source:
    return Source(
        id="lv",
        name="Labs",
        kind=SourceKind.LEVER,
        url=HttpUrl(LV_URL),
        organization="Example Labs",
        official_domains=("examplelabs.example.org",),
    )


def test_greenhouse_keeps_only_internships(gh: Source) -> None:
    items = parse_greenhouse(gh, read("ats/greenhouse_board.json"), GH_URL)
    titles = [i.title.value for i in items]
    assert "Senior Staff Engineer, Controls" not in titles
    assert len(items) == 4


def test_greenhouse_fields_and_evidence(gh: Source) -> None:
    first = parse_greenhouse(gh, read("ats/greenhouse_board.json"), GH_URL)[0]
    assert first.title.evidence.selector == "jobs[0].title"
    assert first.apply_url.value == "https://boards.greenhouse.io/atlasdemoacme/jobs/101"
    assert first.location.value == "Pittsburgh, PA, United States"
    assert first.organization.value == "Acme Robotics"
    assert first.organization.evidence.selector == "jobs[0].company_name"
    assert first.deadline_text.value == "31 January 2027"
    assert "<p>" not in (first.description.value or "")


def test_greenhouse_double_encoded_content_is_decoded(gh: Source) -> None:
    items = parse_greenhouse(gh, read("ats/greenhouse_board.json"), GH_URL)
    defense = next(i for i in items if "Defense" in (i.title.value or ""))
    assert defense.description.value is not None
    assert "&lt;" not in defense.description.value
    assert "<p>" not in defense.description.value
    assert "U.S. citizen" in defense.description.value


def test_greenhouse_custom_title_pattern(gh: Source) -> None:
    src = gh.model_copy(update={"title_pattern": r"(?i)senior"})
    items = parse_greenhouse(src, read("ats/greenhouse_board.json"), GH_URL)
    assert [i.title.value for i in items] == ["Senior Staff Engineer, Controls"]


def test_lever_fields_and_registry_org(lv: Source) -> None:
    items = parse_lever(lv, read("ats/lever_board.json"), LV_URL)
    assert [i.title.value for i in items] == [
        "Product Design Intern",
        "Software Engineering Intern",
        "Marketing Intern",
    ]
    first = items[0]
    assert first.apply_url.value == "https://jobs.lever.co/atlasdemolabs/a1b2"
    assert first.location.value == "Kigali, Rwanda"
    assert first.deadline_text.value == "20 January 2027"
    assert first.organization.evidence.selector == "registry:organization"
    assert "Portfolio of design work" in (first.description.value or "")


def test_lever_html_instead_of_json_fails_cleanly(lv: Source) -> None:
    with pytest.raises(BoardParseError, match="HTML"):
        parse_lever(lv, "<html>busy</html>", LV_URL)


@pytest.mark.parametrize("payload", ["not json", "{}", json.dumps({"jobs": "x"})])
def test_greenhouse_bad_payloads(gh: Source, payload: str) -> None:
    with pytest.raises(BoardParseError):
        parse_greenhouse(gh, payload, GH_URL)


def test_lever_bad_payload(lv: Source) -> None:
    with pytest.raises(BoardParseError):
        parse_lever(lv, json.dumps({"postings": []}), LV_URL)


def test_junk_entries_skipped(gh: Source, lv: Source) -> None:
    assert parse_greenhouse(gh, json.dumps({"jobs": [1, None, {"title": None}]}), GH_URL) == []
    assert parse_lever(lv, json.dumps(["x", {"text": 5}]), LV_URL) == []
