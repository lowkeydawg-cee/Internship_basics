"""Deadline alerts and new matches, kept on this computer.

Alerts reach the student in ways they control:

* the dashboard shows them at the top of the results;
* ``backtoit alerts`` prints them, for a terminal or a scheduled task the student sets up;
* a calendar file (.ics) the student imports into their phone or computer calendar, with
  reminders 7 days and 2 days before each deadline. The calendar app does the reminding;
* phone push notifications, only if the student turns them on (see ``notify``). Those
  carry public listing details only, never the CV or the profile.

Only listings that are open, in the Rwanda feed and not blocked by a rule count. A "new
match" is one BackToIt rates a strong or possible match that the student has not marked
as seen yet.
"""

from __future__ import annotations

from collections.abc import Iterable, Set
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum

from opportunity_atlas.matching.cv_match import MatchResult
from opportunity_atlas.matching.score import Recommendation

SOON_DAYS = 7
URGENT_DAYS = 2
REMINDER_DAYS = (SOON_DAYS, URGENT_DAYS)


class AlertKind(StrEnum):
    DEADLINE_URGENT = "deadline_2"  # 0 to 2 days left
    DEADLINE_SOON = "deadline_7"  # 3 to 7 days left
    NEW_MATCH = "new_match"


@dataclass(frozen=True)
class Alert:
    kind: AlertKind
    opportunity_id: str
    title: str
    organization: str | None
    deadline: date | None
    days_left: int | None
    score: int
    headline: str  # plain words: "Closes tomorrow", "New match"

    @property
    def mark(self) -> tuple[str, str]:
        return (self.opportunity_id, self.kind.value)


def worth_tracking(r: MatchResult) -> bool:
    """Open, in the Rwanda feed, and no rule found that blocks the student."""
    return r.open and r.in_default_feed and r.eligibility.outcome.value != "blocked"


def _days_text(days: int) -> str:
    if days == 0:
        return "Closes today"
    if days == 1:
        return "Closes tomorrow"
    return f"{days} days left"


def _alert(r: MatchResult, kind: AlertKind, headline: str) -> Alert:
    return Alert(
        kind=kind,
        opportunity_id=r.opportunity_id,
        title=r.title,
        organization=r.organization,
        deadline=r.deadline,
        days_left=r.days_left,
        score=r.score.total,
        headline=headline,
    )


def compute_alerts(
    results: Iterable[MatchResult], marks: Set[tuple[str, str]] = frozenset()
) -> list[Alert]:
    """Alerts the student has not dealt with, most urgent first."""
    out: list[Alert] = []
    for r in results:
        if not worth_tracking(r):
            continue
        if r.days_left is not None and 0 <= r.days_left <= SOON_DAYS:
            kind = (
                AlertKind.DEADLINE_URGENT if r.days_left <= URGENT_DAYS else AlertKind.DEADLINE_SOON
            )
            if (r.opportunity_id, kind.value) not in marks:
                out.append(_alert(r, kind, _days_text(r.days_left)))
        good = r.score.recommendation in (
            Recommendation.STRONG_MATCH,
            Recommendation.POSSIBLE_MATCH,
        )
        if good and (r.opportunity_id, AlertKind.NEW_MATCH.value) not in marks:
            out.append(_alert(r, AlertKind.NEW_MATCH, "New match"))
    order = {AlertKind.DEADLINE_URGENT: 0, AlertKind.DEADLINE_SOON: 1, AlertKind.NEW_MATCH: 2}
    out.sort(
        key=lambda a: (
            order[a.kind],
            a.days_left if a.days_left is not None else 10_000,
            -a.score,
            a.title,
        )
    )
    return out


def digest(alerts: list[Alert]) -> str:
    """The alerts as plain text, for the terminal."""
    if not alerts:
        return "No alerts. Nothing closes within 7 days and there are no new matches."
    lines = [f"{len(alerts)} alert{'s' if len(alerts) != 1 else ''}:"]
    for a in alerts:
        who = f" ({a.organization})" if a.organization else ""
        when = f", deadline {a.deadline.isoformat()}" if a.deadline else ""
        lines.append(f"  - {a.headline}: {a.title}{who}{when}, score {a.score}/100")
    lines.append("Open http://127.0.0.1:8765/dashboard to read why each one was picked.")
    return "\n".join(lines)


# --- Calendar file (RFC 5545) ------------------------------------------------------


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "")
    )


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next line after a space."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts: list[str] = []
    chunk = b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(chunk) + len(b) > (75 if not parts else 74):
            parts.append(chunk.decode("utf-8"))
            chunk = b""
        chunk += b
    parts.append(chunk.decode("utf-8"))
    return "\r\n ".join(parts)


def calendar(
    results: Iterable[MatchResult],
    links: dict[str, str] | None = None,
    now: datetime | None = None,
) -> str:
    """One all-day event per tracked deadline, with reminders 7 and 2 days before.

    ``links`` maps a listing id to its official page, shown in the event.
    """
    links = links or {}
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//BackToIt//Deadline reminders//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:BackToIt deadlines",
    ]
    for r in results:
        if not worth_tracking(r) or r.deadline is None or (r.days_left or 0) < 0:
            continue
        day = r.deadline.strftime("%Y%m%d")
        end = date.fromordinal(r.deadline.toordinal() + 1).strftime("%Y%m%d")
        who = f" ({r.organization})" if r.organization else ""
        desc = (
            f"Deadline for {r.title}{who}. Score {r.score.total}/100, "
            f"{r.verification.label.lower()}. Check the official page and apply there yourself: "
            "BackToIt never applies for you."
        )
        link = links.get(r.opportunity_id)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{r.opportunity_id.replace(':', '-')}@backtoit.local",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day}",
            f"DTEND;VALUE=DATE:{end}",
            _fold(f"SUMMARY:{_escape('Deadline: ' + r.title)}"),
            _fold(f"DESCRIPTION:{_escape(desc + (' ' + link if link else ''))}"),
        ]
        if link:
            lines.append(_fold(f"URL:{link}"))
        lines.append("TRANSP:TRANSPARENT")
        for days in REMINDER_DAYS:
            lines += [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                _fold(f"DESCRIPTION:{_escape(f'{days} days left: {r.title}')}"),
                f"TRIGGER:-P{days}D",
                "END:VALARM",
            ]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
