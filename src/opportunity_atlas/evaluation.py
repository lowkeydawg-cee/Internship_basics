"""Eval set: compare what BackToIt decided with answers a person wrote by reading each page.

The answers live in ``eval/labels.toml``. Each real listing from the saved snapshots has
four answers, each with a word-for-word quote from a saved page:

* ``type``: what kind of opportunity it is (see ``matching.opportunity_type``)
* ``deadline``: ``YYYY-MM-DD``, ``none`` (the page states no deadline), or ``unknown``
* ``rwanda``: the Rwanda relevance class
* ``state``: ``open`` or ``closed`` on the labels' ``as_of`` date, or ``unknown``

``unknown`` and ``skip`` answers are not scored: they mark a fact the saved pages do not
settle (a scanned PDF, two sources that disagree, a round-up post with many deadlines).
They are counted separately so the gap stays visible.

Labels are drafts until a person confirms them (``confirmed = true``). The scorecard
says how many are confirmed, so a number from unconfirmed answers is never presented
as measured accuracy.
"""

from __future__ import annotations

import html
import json
import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator

from opportunity_atlas.adapters.pdf_text import extract_pdf_text
from opportunity_atlas.domain.models import Opportunity, ReviewStatus
from opportunity_atlas.matching.opportunity_type import OpportunityType, classify
from opportunity_atlas.matching.rwanda import RwandaRelevance
from opportunity_atlas.net.urls import canonicalize_url

FIELDS: tuple[str, ...] = ("type", "deadline", "rwanda", "state")
NOT_SCORED = frozenset({"unknown", "skip"})
LABELS_FILE = Path("eval/labels.toml")
SNAPSHOT_DIR = Path("demo/real")


class Label(BaseModel):
    """One listing's answers. Every scored answer carries a quote from a saved page."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str
    title: str
    snapshot: str  # file in demo/real the quotes come from
    type: str
    type_quote: str = ""
    type_snapshot: str | None = None
    deadline: str
    deadline_quote: str = ""
    deadline_snapshot: str | None = None  # when the deadline is in another file (a PDF)
    rwanda: str
    rwanda_quote: str = ""
    rwanda_snapshot: str | None = None
    state: str
    state_quote: str = ""
    state_snapshot: str | None = None
    note: str = ""
    confirmed: bool = False

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        if v not in NOT_SCORED:
            OpportunityType(v)
        return v

    @field_validator("rwanda")
    @classmethod
    def _rwanda(cls, v: str) -> str:
        if v not in NOT_SCORED:
            RwandaRelevance(v)
        return v

    @field_validator("deadline")
    @classmethod
    def _deadline(cls, v: str) -> str:
        if v not in NOT_SCORED and v != "none":
            date.fromisoformat(v)
        return v

    @field_validator("state")
    @classmethod
    def _state(cls, v: str) -> str:
        if v not in NOT_SCORED | {"open", "closed"}:
            raise ValueError(f"state must be open, closed, unknown or skip, not {v!r}")
        return v

    def answer(self, name: str) -> str:
        return str(getattr(self, name))

    def quote(self, name: str) -> str:
        return str(getattr(self, f"{name}_quote"))

    def quote_file(self, name: str) -> str:
        override = getattr(self, f"{name}_snapshot", None)
        return str(override) if override else self.snapshot


class LabelSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    as_of: date
    note: str = ""
    listing: tuple[Label, ...]


def load_labels(path: Path = LABELS_FILE) -> LabelSet:
    with path.open("rb") as fh:
        return LabelSet.model_validate(tomllib.load(fh))


# --- what BackToIt decided -------------------------------------------------------------


def predict(o: Opportunity, as_of: date) -> dict[str, str]:
    """BackToIt's own answer for each field, in the labels' vocabulary."""
    closed = (
        o.closed_at is not None
        or o.status is ReviewStatus.EXPIRED
        or (o.deadline is not None and o.deadline < as_of)
    )
    return {
        "type": classify(o.candidate).type.value,
        "deadline": o.deadline.isoformat() if o.deadline else "none",
        "rwanda": o.relevance_category or "none",
        "state": "closed" if closed else "open",
    }


# --- quote checks ----------------------------------------------------------------------

_CODE = re.compile(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>")
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    text = _CODE.sub(" ", text)
    text = html.unescape(html.unescape(text))
    text = _TAG.sub(" ", text)
    return _SPACE.sub(" ", text).strip()


def _json_strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _json_strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _json_strings(v)


def snapshot_text(path: Path) -> str:
    """Plain text of a saved page, for checking that a quote is really on it."""
    data = path.read_bytes()
    if path.suffix == ".pdf":
        raw = extract_pdf_text(data).text or ""
    elif path.suffix == ".json":
        raw = " ".join(_json_strings(json.loads(data)))
    else:
        raw = data.decode("utf-8", errors="replace")
    return _normalize(raw)


def missing_quotes(labels: LabelSet, snapshot_dir: Path = SNAPSHOT_DIR) -> list[str]:
    """Every scored answer whose quote is absent, or not word for word on its page."""
    cache: dict[str, str] = {}
    problems: list[str] = []
    for lab in labels.listing:
        for name in FIELDS:
            if lab.answer(name) in NOT_SCORED:
                continue
            quote = _normalize(lab.quote(name))
            if not quote:
                problems.append(f"{lab.title}: {name} has no quote")
                continue
            fname = lab.quote_file(name)
            if fname not in cache:
                cache[fname] = snapshot_text(snapshot_dir / fname)
            if quote not in cache[fname]:
                problems.append(f"{lab.title}: {name} quote not found in {fname}: {quote[:80]!r}")
    return problems


# --- scorecard -------------------------------------------------------------------------


@dataclass
class FieldScore:
    correct: int = 0
    scored: int = 0
    not_scored: int = 0

    @property
    def percent(self) -> float:
        return 100.0 * self.correct / self.scored if self.scored else 0.0


@dataclass(frozen=True)
class Miss:
    title: str
    field: str
    expected: str
    got: str
    quote: str


@dataclass
class Scorecard:
    as_of: date
    labelled: int
    confirmed: int
    fields: dict[str, FieldScore] = field(default_factory=dict)
    misses: list[Miss] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)  # labelled, not in the database
    unlabelled: list[str] = field(default_factory=list)  # in the database, no label

    def to_json(self) -> dict[str, object]:
        return {
            "as_of": self.as_of.isoformat(),
            "labelled": self.labelled,
            "confirmed": self.confirmed,
            "fields": {
                k: {"correct": v.correct, "scored": v.scored, "not_scored": v.not_scored}
                for k, v in self.fields.items()
            },
            "misses": [m.__dict__ for m in self.misses],
            "not_found": self.not_found,
            "unlabelled": self.unlabelled,
        }


def score(labels: LabelSet, opportunities: Iterable[Opportunity]) -> Scorecard:
    by_url = {o.canonical_url: o for o in opportunities}
    card = Scorecard(
        as_of=labels.as_of,
        labelled=len(labels.listing),
        confirmed=sum(1 for lab in labels.listing if lab.confirmed),
        fields={name: FieldScore() for name in FIELDS},
    )
    seen: set[str] = set()
    for lab in labels.listing:
        url = canonicalize_url(lab.url)
        o = by_url.get(url)
        if o is None:
            card.not_found.append(lab.title)
            continue
        seen.add(url)
        got = predict(o, labels.as_of)
        for name in FIELDS:
            fs = card.fields[name]
            expected = lab.answer(name)
            if expected in NOT_SCORED:
                fs.not_scored += 1
                continue
            fs.scored += 1
            if got[name] == expected:
                fs.correct += 1
            else:
                card.misses.append(Miss(lab.title, name, expected, got[name], lab.quote(name)))
    card.unlabelled = sorted(o.title for url, o in by_url.items() if url not in seen)
    return card


_FIELD_NAMES = {
    "type": "What kind",
    "deadline": "Deadline",
    "rwanda": "Rwanda class",
    "state": "Open or closed",
}


def render(card: Scorecard) -> str:
    lines = [
        f"BackToIt eval set: {card.labelled} real listings, answers as of {card.as_of}",
        f"Confirmed by a person: {card.confirmed} of {card.labelled}"
        + ("" if card.confirmed == card.labelled else " (the rest are draft answers)"),
        "",
    ]
    for name, fs in card.fields.items():
        lines.append(
            f"  {_FIELD_NAMES[name]:<15} {fs.correct:>3} / {fs.scored:<3} right "
            f"({fs.percent:5.1f}%)   not scored: {fs.not_scored}"
        )
    if card.misses:
        lines += ["", "Where BackToIt disagrees with the answers:"]
        for m in card.misses:
            lines.append(f"  - {m.title[:70]}")
            lines.append(f"      {_FIELD_NAMES[m.field]}: expected {m.expected}, got {m.got}")
            if m.quote:
                lines.append(f"      page says: {m.quote[:160]}")
    if card.not_found:
        lines += ["", "Labelled but not found in the database (snapshot changed?):"]
        lines += [f"  - {t}" for t in card.not_found]
    if card.unlabelled:
        lines += ["", "In the database without an answer yet:"]
        lines += [f"  - {t}" for t in card.unlabelled]
    return "\n".join(lines)
