"""Parsed mail messages and the two places they come from: Gmail (IMAP) or a folder."""

from __future__ import annotations

import contextlib
import email
import email.policy
import hashlib
import imaplib
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Protocol

from bs4 import BeautifulSoup

from opportunity_atlas.mail.settings import MailSettings

MAX_MESSAGES = 400
MAX_BYTES = 300_000  # only the first part of a large message is read
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_QUOTED_REPLY = re.compile(
    r"(?im)^(on .{4,200}wrote:|le .{4,200}a écrit\s*:|-{2,}\s*original message\s*-{2,}|from: .+)$"
)


@dataclass(frozen=True)
class MailMessage:
    message_id: str
    sender_name: str
    sender: str  # lower-case address
    subject: str
    received_at: datetime
    text: str  # the new part only: quoted earlier mail is cut off
    links: tuple[str, ...]

    @property
    def sender_host(self) -> str:
        return self.sender.rpartition("@")[2]

    @property
    def key(self) -> str:
        base = self.message_id or f"{self.sender}|{self.subject}|{self.received_at.isoformat()}"
        return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]


def _strip_quoted(text: str) -> str:
    m = _QUOTED_REPLY.search(text)
    if m:
        text = text[: m.start()]
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(">"))


def parse_message(raw: bytes) -> MailMessage | None:
    msg = email.message_from_bytes(raw[:MAX_BYTES], policy=email.policy.default)
    if not isinstance(msg, EmailMessage):
        return None
    name, addr = parseaddr(str(msg.get("From", "")))
    if "@" not in addr:
        return None
    try:
        when = parsedate_to_datetime(str(msg.get("Date", "")))
        when = when if when.tzinfo else when.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        when = datetime.now(UTC)
    text, links = "", []
    body = msg.get_body(preferencelist=("plain", "html"))
    html_part = msg.get_body(preferencelist=("html",))
    try:
        if body is not None:
            content = body.get_content()
            if body.get_content_subtype() == "html":
                text = BeautifulSoup(content, "html.parser").get_text("\n")
            else:
                text = str(content)
        if html_part is not None:
            soup = BeautifulSoup(html_part.get_content(), "html.parser")
            links = [str(a.get("href")) for a in soup.find_all("a") if a.get("href")]
    except (LookupError, UnicodeError):
        return None  # unknown charset: skip rather than guess
    text = _strip_quoted(text)
    links += _URL.findall(text)
    return MailMessage(
        message_id=str(msg.get("Message-ID", "")).strip(),
        sender_name=name.strip(),
        sender=addr.strip().lower(),
        subject=" ".join(str(msg.get("Subject", "")).split()),
        received_at=when.astimezone(UTC),
        text=text[:20_000],
        links=tuple(dict.fromkeys(x for x in links if x.startswith(("http://", "https://")))),
    )


class Inbox(Protocol):
    def messages(self, since: date) -> Iterable[MailMessage]: ...


class FolderInbox:
    """*.eml files in a folder: the fictional demo inbox, and tests. Reads every file,
    whatever its date, so the demo keeps working as time passes."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def messages(self, since: date) -> Iterator[MailMessage]:
        for path in sorted(self.folder.glob("*.eml")):
            m = parse_message(path.read_bytes())
            if m is not None:
                yield m


class ImapInbox:
    """Gmail over IMAP, strictly read-only.

    The folder is opened with EXAMINE (``readonly=True``) and bodies are fetched with
    BODY.PEEK, so nothing is marked as read, moved, flagged or deleted.
    """

    def __init__(
        self,
        settings: MailSettings,
        connect: Callable[[str, int], imaplib.IMAP4] | None = None,
    ) -> None:
        self.settings = settings
        self._connect = connect or (lambda host, port: imaplib.IMAP4_SSL(host, port, timeout=30))

    def messages(self, since: date) -> list[MailMessage]:
        s = self.settings
        since = max(since, datetime.now(UTC).date() - timedelta(days=s.lookback_days))
        imap = self._connect(s.host, 993)
        try:
            imap.login(s.address, s.app_password)
            status, _ = imap.select(s.folder, readonly=True)
            if status != "OK":
                raise RuntimeError(f"could not open mail folder {s.folder!r}")
            status, data = imap.uid("SEARCH", "SINCE", since.strftime("%d-%b-%Y"))
            if status != "OK":
                raise RuntimeError("mail search failed")
            uids = (data[0] or b"").split()[-MAX_MESSAGES:]
            out: list[MailMessage] = []
            for uid in uids:
                status, parts = imap.uid("FETCH", uid.decode(), f"(BODY.PEEK[]<0.{MAX_BYTES}>)")
                if status != "OK":
                    continue
                for part in parts:
                    if isinstance(part, tuple) and len(part) == 2:
                        m = parse_message(part[1])
                        if m is not None:
                            out.append(m)
            return out
        finally:
            with contextlib.suppress(imaplib.IMAP4.error, OSError):
                imap.logout()
