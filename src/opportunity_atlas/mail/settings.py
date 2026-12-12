"""Mail settings, from the local gitignored config/mail.toml. Holds no secrets itself."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MAIL_FILE = Path("config/mail.toml")


class MailSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class MailSettings:
    address: str
    # The Desktop OAuth client you download from Google Cloud (gitignored).
    client_file: Path = Path("config/google-oauth-client.json")
    # Where the read-only sign-in token is kept (var/ is gitignored, file mode 600).
    token_file: Path = Path("var/gmail-token.json")
    lookback_days: int = 90

    def __post_init__(self) -> None:
        if "@" not in self.address:
            raise MailSettingsError("address must be an email address")
        if not 1 <= self.lookback_days <= 365:
            raise MailSettingsError("lookback_days must be between 1 and 365")


def load_mail_settings(path: Path = DEFAULT_MAIL_FILE) -> MailSettings | None:
    """None when mail is not set up."""
    if not path.exists():
        return None
    with path.open("rb") as fh:
        data = dict(tomllib.load(fh).get("mail", {}))
    if not data.get("address"):
        return None
    return MailSettings(
        address=str(data["address"]).strip(),
        client_file=Path(str(data.get("client_file", "config/google-oauth-client.json"))),
        token_file=Path(str(data.get("token_file", "var/gmail-token.json"))),
        lookback_days=int(str(data.get("lookback_days", 90))),
    )
