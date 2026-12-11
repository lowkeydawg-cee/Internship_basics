"""Phone alerts through ntfy, a free, open-source push service with no account.

Off until the student turns it on. Their phone subscribes to a private topic (a long
random name) in the ntfy app; BackToIt posts each alert to that topic once.

What leaves this computer, and only for alerts: the listing's public title,
organization, deadline and official link, plus the plain headline ("2 days left",
"New match"). Never the CV, the profile, scores' reasoning or contact details.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from opportunity_atlas.alerts import Alert, AlertKind

DEFAULT_SERVER = "https://ntfy.sh"
MAX_PER_RUN = 8  # more than this become one summary message, so a phone is never flooded
_TOPIC = re.compile(r"^[A-Za-z0-9_-]{12,64}$")
_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"  # no 0/o or 1/l: easy to type on a phone
_PRIORITY = {AlertKind.DEADLINE_URGENT: 5, AlertKind.DEADLINE_SOON: 4, AlertKind.NEW_MATCH: 3}
_TAGS = {
    AlertKind.DEADLINE_URGENT: ["rotating_light"],
    AlertKind.DEADLINE_SOON: ["alarm_clock"],
    AlertKind.NEW_MATCH: ["sparkles"],
}


class PhoneAlertError(Exception):
    """The push service could not be reached or refused the message."""


def new_topic() -> str:
    """A private topic: anyone who knows it can read the alerts, so it is long and random."""
    return "backtoit-" + "".join(secrets.choice(_ALPHABET) for _ in range(14))


def check_server(server: str) -> str:
    s = server.strip().rstrip("/")
    if not (s.startswith("https://") or s.startswith(("http://127.0.0.1", "http://localhost"))):
        raise ValueError("the push server must use https")
    return s


def check_topic(topic: str) -> str:
    if not _TOPIC.match(topic):
        raise ValueError("the topic must be 12 to 64 letters, digits, - or _")
    return topic


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    priority: int
    tags: list[str]
    click: str | None


def message_for(alert: Alert, link: str | None) -> Message:
    org = alert.organization or "Organization not stated"
    when = f"Deadline {alert.deadline.strftime('%-d %b %Y')}" if alert.deadline else ""
    body = " · ".join(x for x in (org, when) if x)
    body += "\nOpen BackToIt to see the evidence. You apply on the official page."
    return Message(
        title=f"{alert.headline}: {alert.title}"[:200],
        body=body,
        priority=_PRIORITY[alert.kind],
        tags=_TAGS[alert.kind],
        click=link if link and link.startswith("https://") else None,
    )


def summary_message(extra: int) -> Message:
    return Message(
        title=f"{extra} more BackToIt alert{'s' if extra != 1 else ''}",
        body="Open the BackToIt dashboard to see them all.",
        priority=3,
        tags=["bell"],
        click=None,
    )


Poster = Callable[[str, dict[str, Any]], None]


def http_poster(timeout: float = 15.0) -> Poster:
    def post(url: str, payload: dict[str, Any]) -> None:
        try:
            r = httpx.post(url, json=payload, timeout=timeout, follow_redirects=False)
        except httpx.HTTPError as e:
            raise PhoneAlertError(f"could not reach {url}: {type(e).__name__}") from e
        if r.status_code >= 400:
            raise PhoneAlertError(f"{url} answered HTTP {r.status_code}")

    return post


def send(server: str, topic: str, msg: Message, post: Poster) -> None:
    payload: dict[str, Any] = {
        "topic": check_topic(topic),
        "title": msg.title,
        "message": msg.body,
        "priority": msg.priority,
        "tags": msg.tags,
    }
    if msg.click:
        payload["click"] = msg.click
    post(check_server(server), payload)


def push_alerts(
    alerts: Iterable[Alert],
    already: set[tuple[str, str]],
    links: Mapping[str, str | None],
    server: str,
    topic: str,
    post: Poster,
) -> list[tuple[str, str]]:
    """Send each alert not sent before, most urgent first. Returns what was sent.

    Stops at the first failure; what was sent before it is still returned, so it is
    recorded and not sent twice.
    """
    pending = [a for a in alerts if a.mark not in already]
    sent: list[tuple[str, str]] = []
    try:
        for a in pending[:MAX_PER_RUN]:
            send(server, topic, message_for(a, links.get(a.opportunity_id)), post)
            sent.append(a.mark)
        if len(pending) > MAX_PER_RUN:
            send(server, topic, summary_message(len(pending) - MAX_PER_RUN), post)
            sent.extend(a.mark for a in pending[MAX_PER_RUN:])
    except PhoneAlertError:
        if not sent:
            raise
    return sent


def welcome_message() -> Message:
    return Message(
        title="BackToIt phone alerts are on",
        body="You will get deadline reminders 7 and 2 days before, and new matches.",
        priority=3,
        tags=["white_check_mark"],
        click=None,
    )
