"""Mail settings, from a local gitignored file or the environment. Never logged."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MAIL_FILE = Path("config/mail.toml")
# Least privilege: only Gmail's IMAP server is accepted.
ALLOWED_HOSTS = frozenset({"imap.gmail.com"})


class MailSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class MailSettings:
    address: str
    app_password: str = field(repr=False)
    host: str = "imap.gmail.com"
    folder: str = "INBOX"
    lookback_days: int = 120

    def __post_init__(self) -> None:
        if "@" not in self.address:
            raise MailSettingsError("address must be an email address")
        if self.host not in ALLOWED_HOSTS:
            raise MailSettingsError(f"host must be one of {sorted(ALLOWED_HOSTS)}")
        if not 1 <= self.lookback_days <= 365:
            raise MailSettingsError("lookback_days must be between 1 and 365")
        if len(self.app_password) != 16 or not self.app_password.isalpha():
            # Google app passwords are 16 letters (shown in groups of four).
            raise MailSettingsError(
                "app_password must be the 16-letter Google app password (spaces are fine)"
            )


def load_mail_settings(
    path: Path = DEFAULT_MAIL_FILE, env: dict[str, str] | None = None
) -> MailSettings | None:
    """Environment wins over the file. None when nothing is configured."""
    e = dict(os.environ) if env is None else env
    data: dict[str, object] = {}
    if path.exists():
        with path.open("rb") as fh:
            data = dict(tomllib.load(fh).get("mail", {}))
    address = e.get("ATLAS_MAIL_ADDRESS") or data.get("address")
    password = e.get("ATLAS_MAIL_APP_PASSWORD") or data.get("app_password")
    if not address or not password:
        return None
    return MailSettings(
        address=str(address).strip(),
        app_password="".join(str(password).split()),
        folder=str(data.get("folder", "INBOX")),
        lookback_days=int(str(data.get("lookback_days", 120))),
    )
