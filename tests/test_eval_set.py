"""The eval set: hand-written answers for every real listing, checked against BackToIt."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from opportunity_atlas.cli import main
from opportunity_atlas.domain.models import Opportunity
from opportunity_atlas.evaluation import (
    FIELDS,
    NOT_SCORED,
    Label,
    LabelSet,
    load_labels,
    missing_quotes,
    render,
    score,
)
from opportunity_atlas.sources import is_demo
from opportunity_atlas.storage.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[1]
LABELS = ROOT / "eval/labels.toml"
SNAPSHOTS = ROOT / "demo/real"


@pytest.fixture(scope="module")
def real(tmp_path_factory: pytest.TempPathFactory) -> Iterator[list[Opportunity]]:
    path = tmp_path_factory.mktemp("eval") / "eval.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    repo = SQLiteRepository(path)
    yield [o for o in repo.list_opportunities() if not is_demo(o.source_id)]
    repo.close()
    mp.undo()


def _label(**over: object) -> Label:
    base: dict[str, object] = {
        "url": "https://example.org/x",
        "title": "x",
        "snapshot": "unhcr_rwanda_feed.xml",
        "type": "scholarship",
        "type_quote": "Application Deadline: 12 November 2026",
        "deadline": "2026-11-12",
        "deadline_quote": "Application Deadline: 12 November 2026",
        "rwanda": "rwandan_eligible_abroad",
        "rwanda_quote": "Application Deadline: 12 November 2026",
        "state": "closed",
        "state_quote": "Application Deadline: 12 November 2026",
    }
    return Label.model_validate(base | over)


def test_labels_load_and_every_answer_has_a_quote_on_its_page() -> None:
    labels = load_labels(LABELS)
    assert len(labels.listing) >= 49
    assert missing_quotes(labels, SNAPSHOTS) == []


def test_labels_are_drafts_until_a_person_confirms_them() -> None:
    # Nobody has checked them yet; the scorecard must say so rather than claim accuracy.
    labels = load_labels(LABELS)
    assert not any(lab.confirmed for lab in labels.listing)


def test_every_real_listing_has_an_answer_and_every_answer_a_listing(
    real: list[Opportunity],
) -> None:
    card = score(load_labels(LABELS), real)
    assert card.not_found == []
    assert card.unlabelled == []
    assert card.labelled == len(real)


def test_scorecard_counts_skips_apart_and_records_misses(real: list[Opportunity]) -> None:
    labels = load_labels(LABELS)
    card = score(labels, real)
    for name in FIELDS:
        fs = card.fields[name]
        skipped = sum(1 for lab in labels.listing if lab.answer(name) in NOT_SCORED)
        assert fs.not_scored == skipped
        assert fs.scored + fs.not_scored == len(labels.listing)
        misses = sum(1 for m in card.misses if m.field == name)
        assert fs.correct == fs.scored - misses


def test_a_wrong_answer_shows_up_as_a_miss(real: list[Opportunity]) -> None:
    labels = load_labels(LABELS)
    first = labels.listing[0]
    wrong_type = "volunteer" if first.type != "volunteer" else "research"
    changed = LabelSet(
        as_of=labels.as_of,
        listing=(first.model_copy(update={"type": wrong_type}),),
    )
    card = score(changed, real)
    assert [(m.field, m.expected) for m in card.misses if m.field == "type"] == [
        ("type", wrong_type)
    ]
    assert "expected volunteer" in render(card) or "expected research" in render(card)


def test_a_quote_that_is_not_on_the_page_is_caught() -> None:
    lab = _label(deadline_quote="Application Deadline: 13 November 2026")
    problems = missing_quotes(LabelSet(as_of=date(2026, 12, 7), listing=(lab,)), SNAPSHOTS)
    assert len(problems) == 1
    assert "deadline quote not found" in problems[0]


def test_a_scored_answer_without_a_quote_is_caught() -> None:
    lab = _label(rwanda_quote="")
    problems = missing_quotes(LabelSet(as_of=date(2026, 12, 7), listing=(lab,)), SNAPSHOTS)
    assert problems == ["x: rwanda has no quote"]


def test_skipped_answers_need_no_quote() -> None:
    lab = _label(rwanda="skip", rwanda_quote="", deadline="unknown", deadline_quote="")
    assert missing_quotes(LabelSet(as_of=date(2026, 12, 7), listing=(lab,)), SNAPSHOTS) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("type", "job"),
        ("rwanda", "rwanda"),
        ("deadline", "12 November"),
        ("state", "maybe"),
    ],
)
def test_answers_outside_the_vocabulary_are_rejected(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        _label(**{field: value})


def test_eval_command_prints_a_json_scorecard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("ATLAS_DATABASE_PATH", str(tmp_path / "unused.db"))
    monkeypatch.setenv("ATLAS_PROFILE_FILE", str(tmp_path / "absent.toml"))
    assert main(["eval", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["labelled"] >= 49
    assert set(out["fields"]) == set(FIELDS)
    assert out["not_found"] == []
    # The throwaway replay never touches the user's own database.
    assert not (tmp_path / "unused.db").exists()


def test_eval_command_refuses_labels_with_a_missing_quote(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ROOT)
    bad = tmp_path / "labels.toml"
    text = LABELS.read_text("utf-8")
    bad.write_text(
        text.replace("Application Deadline 1 March 2027", "Application Deadline 2 March 2027"),
        "utf-8",
    )
    assert main(["eval", "--labels", str(bad)]) == 2
    assert "not on its page" in capsys.readouterr().out
