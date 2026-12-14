"""The "What to send" pack for one listing, and recommendation-letter reminders."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from opportunity_atlas.documents.requirements import Requirement, find_requirements
from opportunity_atlas.domain.models import Opportunity

ASK_EARLY_DAYS = 21  # recommenders usually need two to three weeks


@dataclass(frozen=True)
class PackItem:
    req: Requirement
    ready: bool
    source: str  # "listing" or "announcement"


def pack_for(o: Opportunity, ready: set[str]) -> list[PackItem]:
    c = o.candidate
    items: dict[str, PackItem] = {}
    texts = [("listing", f"{c.title.value or ''}. {c.description.value or ''}")]
    if c.requirements is not None and c.requirements.value:
        texts.insert(0, ("announcement", c.requirements.value))
    for source, text in texts:
        for r in find_requirements(text):
            items.setdefault(r.key, PackItem(r, r.key in ready, source))
    return list(items.values())


@dataclass(frozen=True)
class LetterNudge:
    opportunity_id: str
    title: str
    needed: int
    have: int
    days_left: int | None
    urgent: bool


def letter_nudges(
    opps: list[Opportunity],
    tracked: set[str],
    recommenders: list[dict[str, str | None]],
    today: date,
) -> list[LetterNudge]:
    """Tracked listings that need recommendation letters you have not secured yet."""
    out: list[LetterNudge] = []
    for o in opps:
        if o.id not in tracked:
            continue
        req = next((i.req for i in pack_for(o, set()) if i.req.key == "recommendations"), None)
        if req is None:
            continue
        needed = req.count or 1
        have = sum(
            1
            for r in recommenders
            if r["opportunity_id"] == o.id and r["status"] in ("promised", "sent")
        )
        if have >= needed:
            continue
        days = (o.deadline - today).days if o.deadline else None
        if days is not None and days < 0:
            continue
        out.append(
            LetterNudge(
                o.id,
                str(o.candidate.title.value or o.title),
                needed,
                have,
                days,
                days is not None and days <= ASK_EARLY_DAYS,
            )
        )
    return sorted(out, key=lambda n: (n.days_left is None, n.days_left or 0))
