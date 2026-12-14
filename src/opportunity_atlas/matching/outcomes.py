"""Learn from replies: which kinds of places answer your applications.

Counts only what your own tracker shows (and what the inbox reader recorded there).
An application counts once it has been sent; one still waiting for less than
FOLLOW_UP_AFTER_DAYS is left out, because it has not had a fair chance to be answered.
A group needs MIN_SENT_GROUP applications before it says anything, and the whole page
needs MIN_SENT_TOTAL; below that BackToIt says "not enough data yet" rather than guess.

The ranking nudge is small and only ever lifts a listing: a group must answer clearly
more often than your average, and the reason is shown as its own step.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from statistics import median

from opportunity_atlas.applications import FOLLOW_UP_AFTER_DAYS, Application
from opportunity_atlas.domain.models import Opportunity
from opportunity_atlas.matching.opportunity_type import classify

MIN_SENT_TOTAL = 5
MIN_SENT_GROUP = 3
LIFT = 0.2  # a group must beat your average answer rate by 20 points
BONUS = 5  # score points added to a listing in such a group
ANSWERED = frozenset({"replied", "interview", "offer", "rejected"})
POSITIVE = frozenset({"interview", "offer"})
DIMENSIONS = {"source": "Where it was posted", "kind": "Kind", "where": "Rwanda link"}


def group_keys(o: Opportunity) -> list[tuple[str, str, str]]:
    """(dimension, key, label) for each way a listing is grouped."""
    kind = classify(o.candidate)
    out = [
        ("source", o.source_id, o.organization or o.source_id),
        ("kind", kind.type.value, kind.label),
    ]
    if o.relevance_category:
        out.append(("where", o.relevance_category, o.relevance_category.replace("_", " ")))
    return out


@dataclass(frozen=True)
class GroupOutcome:
    dimension: str
    key: str
    label: str
    sent: int
    answered: int
    positive: int
    median_days: float | None

    @property
    def rate(self) -> float:
        return self.answered / self.sent if self.sent else 0.0

    @property
    def enough(self) -> bool:
        return self.sent >= MIN_SENT_GROUP


@dataclass(frozen=True)
class Lessons:
    sent: int
    answered: int
    positive: int
    too_early: int  # sent, but still inside the fair waiting time
    median_days: float | None
    groups: tuple[GroupOutcome, ...]

    @property
    def enough(self) -> bool:
        return self.sent >= MIN_SENT_TOTAL

    @property
    def rate(self) -> float:
        return self.answered / self.sent if self.sent else 0.0

    def lift_for(self, o: Opportunity) -> GroupOutcome | None:
        """The group that answers you clearly more than average, if any."""
        if not self.enough:
            return None
        index = {(g.dimension, g.key): g for g in self.groups}
        best: GroupOutcome | None = None
        for dim, key, _ in group_keys(o):
            g = index.get((dim, key))
            if g is None or not g.enough or g.answered < 2 or g.rate < self.rate + LIFT:
                continue
            if best is None or (g.rate, g.sent) > (best.rate, best.sent):
                best = g
        return best


def _days(a: Application) -> int | None:
    if not a.applied_at or not a.replied_at:
        return None
    return max(
        0, (date.fromisoformat(a.replied_at[:10]) - date.fromisoformat(a.applied_at[:10])).days
    )


def learn(
    apps: dict[str, Application],
    opps: dict[str, Opportunity],
    today: date | None = None,
) -> Lessons:
    today = today or datetime.now(UTC).date()
    counted: list[tuple[Application, Opportunity]] = []
    too_early = 0
    for a in apps.values():
        o = opps.get(a.opportunity_id)
        if o is None or not a.applied_at or a.status in ("saved", "withdrawn"):
            continue
        waited = a.days_waiting(today)
        if waited is not None and waited < FOLLOW_UP_AFTER_DAYS:
            too_early += 1
            continue
        counted.append((a, o))

    buckets: dict[tuple[str, str], tuple[str, list[Application]]] = {}
    for a, o in counted:
        for dim, key, label in group_keys(o):
            buckets.setdefault((dim, key), (label, []))[1].append(a)

    def _summary(items: list[Application]) -> tuple[int, int, int, float | None]:
        days = [d for d in (_days(a) for a in items if a.status in ANSWERED) if d is not None]
        return (
            len(items),
            sum(1 for a in items if a.status in ANSWERED),
            sum(1 for a in items if a.status in POSITIVE),
            float(median(days)) if days else None,
        )

    groups = []
    for (dim, key), (label, items) in buckets.items():
        sent, answered, positive, med = _summary(items)
        groups.append(GroupOutcome(dim, key, label, sent, answered, positive, med))
    groups.sort(key=lambda g: (list(DIMENSIONS).index(g.dimension), -g.sent, -g.rate, g.label))
    sent, answered, positive, med = _summary([a for a, _ in counted])
    return Lessons(sent, answered, positive, too_early, med, tuple(groups))
