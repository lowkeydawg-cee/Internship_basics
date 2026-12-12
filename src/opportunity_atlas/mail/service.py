"""One inbox check: read, decide, store. Shared by the CLI and the tests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from opportunity_atlas.applications import MailFindingRow
from opportunity_atlas.domain.models import Source
from opportunity_atlas.mail.messages import Inbox
from opportunity_atlas.mail.reader import Finding, read_inbox, tracked_from
from opportunity_atlas.storage.repository import SQLiteRepository


@dataclass(frozen=True)
class CheckResult:
    read: int
    matched: int
    new: int
    updated: int
    review: int
    suspicious: int


def _row(f: Finding) -> MailFindingRow:
    return MailFindingRow(
        id=f.key,
        opportunity_id=f.opportunity_id,
        kind=f.kind.value,
        decision=f.decision.value,
        new_status=f.new_status,
        sender=f.message.sender,
        subject=f.message.subject[:200],
        received_at=f.message.received_at.isoformat(timespec="seconds"),
        quote=f.quote,
        reasons=f.reasons,
        also=f.also,
    )


def check_inbox(
    repo: SQLiteRepository,
    inbox: Inbox,
    sources: dict[str, Source],
    own_address: str = "",
    today: date | None = None,
) -> CheckResult:
    """Read mail since the earliest tracked application and record what it says."""
    apps = repo.applications()
    if not apps:
        repo.record_mail([], 0, None)
        return CheckResult(0, 0, 0, 0, 0, 0)
    opps = {o.id: o for o in repo.list_opportunities()}
    tracked = tracked_from(apps, opps, {k: s.official_domains for k, s in sources.items()})
    today = today or datetime.now(UTC).date()
    starts = [a.applied_at or a.updated_at for a in apps.values()]
    since = min(date.fromisoformat(x[:10]) for x in starts) - timedelta(days=3)
    messages = list(inbox.messages(since=min(since, today)))
    findings = read_inbox(messages, tracked, own_address)
    seen = {f.id for f in repo.mail_findings()}
    fresh = [f for f in findings if f.key not in seen]
    new = repo.record_mail([_row(f) for f in fresh], len(messages), None)
    return CheckResult(
        read=len(messages),
        matched=len(findings),
        new=new,
        updated=sum(1 for f in fresh if f.decision.value == "updated"),
        review=sum(1 for f in fresh if f.decision.value == "review"),
        suspicious=sum(1 for f in fresh if f.decision.value == "suspicious"),
    )
