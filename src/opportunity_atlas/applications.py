"""The student's application tracker: what they saved, applied to, and heard back from.

BackToIt never applies by itself. The student opens the official page, applies there,
and records the step here, so the dashboard can show what is still waiting for a reply
and when to follow up.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

STATUSES: tuple[str, ...] = (
    "saved",
    "applied",
    "replied",
    "interview",
    "offer",
    "rejected",
    "withdrawn",
)

STATUS_LABELS: dict[str, str] = {
    "saved": "Saved",
    "applied": "Applied, waiting",
    "replied": "Replied",
    "interview": "Interview",
    "offer": "Offer",
    "rejected": "Not selected",
    "withdrawn": "Withdrawn",
}

# Screen groups, in the order the student cares about them.
GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("pending", "Waiting for a reply", ("applied",)),
    ("heard", "They replied", ("replied", "interview", "offer")),
    ("saved", "Saved, not applied yet", ("saved",)),
    ("closed", "Closed", ("rejected", "withdrawn")),
)

# After this many days with no reply, the tracker suggests a polite follow-up.
FOLLOW_UP_AFTER_DAYS = 14


@dataclass(frozen=True)
class Application:
    opportunity_id: str
    status: str
    applied_at: str | None
    replied_at: str | None
    note: str
    updated_at: str

    @property
    def label(self) -> str:
        return STATUS_LABELS[self.status]

    def days_waiting(self, today: date | None = None) -> int | None:
        """Days since applying, while still waiting; None once there is an answer."""
        if self.status != "applied" or not self.applied_at:
            return None
        today = today or datetime.now(UTC).date()
        return max(0, (today - date.fromisoformat(self.applied_at[:10])).days)

    def needs_follow_up(self, today: date | None = None) -> bool:
        waited = self.days_waiting(today)
        return waited is not None and waited >= FOLLOW_UP_AFTER_DAYS


@dataclass(frozen=True)
class MailFindingRow:
    """One stored inbox finding (see opportunity_atlas.mail.reader)."""

    id: str
    opportunity_id: str | None
    kind: str
    decision: str
    new_status: str | None
    sender: str
    subject: str
    received_at: str
    quote: str
    reasons: list[str]
    also: list[str]
