"""Gmail through Google sign-in with the read-only permission only.

The permission (OAuth scope) is ``gmail.readonly``: Google itself refuses any attempt to
send, delete, label or change mail with it. Sign-in happens in your own browser; the
token Google returns is kept in a private file on this computer (``var/``, gitignored)
and is never logged, shown or committed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import urllib.parse
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

from opportunity_atlas.mail.messages import MAX_MESSAGES, MailMessage, parse_message

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  # nosec B105 - a URL
API = "https://gmail.googleapis.com/gmail/v1/users/me"
REVOKE_HELP = "https://myaccount.google.com/permissions"


class GoogleMailError(RuntimeError):
    pass


@dataclass(frozen=True)
class OAuthClient:
    """The "Desktop app" OAuth client you create once in Google Cloud."""

    client_id: str
    client_secret: str = field(repr=False)

    @classmethod
    def from_file(cls, path: Path) -> OAuthClient:
        if not path.exists():
            raise GoogleMailError(
                f"{path} not found: download your Desktop OAuth client JSON from Google Cloud"
                " (APIs & Services > Credentials) and save it there"
            )
        data = json.loads(path.read_text("utf-8"))
        block = data.get("installed")
        if not isinstance(block, dict):
            raise GoogleMailError(
                f"{path} is not a Desktop app client (expected an 'installed' section)"
            )
        return cls(str(block["client_id"]), str(block["client_secret"]))


def _write_private(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    path.chmod(0o600)


def _check_scope(granted: str) -> None:
    """Refuse a token with any permission beyond read-only Gmail."""
    scopes = set(granted.split())
    if scopes != {SCOPE}:
        raise GoogleMailError(
            "Google granted different permissions than read-only Gmail "
            f"({' '.join(sorted(scopes)) or 'none'}); the token was not saved"
        )


def sign_in(
    client: OAuthClient,
    token_file: Path,
    http: httpx.Client | None = None,
    open_browser: Callable[[str], object] = webbrowser.open,
    timeout_seconds: float = 300,
) -> str:
    """Sign in with Google in your browser and keep the read-only token.

    Uses the loopback flow with PKCE: Google sends you back to a one-time page on
    127.0.0.1 on this computer. Returns the email address that signed in, if Google
    says it, else "".
    """
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    state = secrets.token_urlsafe(24)
    got: dict[str, str] = {}
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if q.get("state") == state and ("code" in q or "error" in q):
                got.update(q)
                done.set()
                body = b"BackToIt: signed in. You can close this tab."
            else:
                body = b"BackToIt: this link is not the sign-in reply."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return  # keep the code out of logs

    server = HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}/"
    url = (
        AUTH_URL
        + "?"
        + urllib.parse.urlencode(
            {
                "client_id": client.client_id,
                "redirect_uri": redirect,
                "response_type": "code",
                "scope": SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
    )
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        print(f"Opening Google sign-in. If no browser opens, visit:\n{url}", flush=True)
        open_browser(url)
        if not done.wait(timeout_seconds):
            raise GoogleMailError("sign-in timed out; run `backtoit inbox --connect` again")
    finally:
        server.shutdown()
        server.server_close()
    if "error" in got:
        raise GoogleMailError(f"Google sign-in was not completed ({got['error']})")
    own = http is None
    http = http or httpx.Client(timeout=30)
    try:
        r = http.post(
            TOKEN_URL,
            data={
                "code": got["code"],
                "client_id": client.client_id,
                "client_secret": client.client_secret,
                "redirect_uri": redirect,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
        if r.status_code != 200:
            raise GoogleMailError(f"Google refused the sign-in code (HTTP {r.status_code})")
        tok = r.json()
        _check_scope(str(tok.get("scope", "")))
        if not tok.get("refresh_token"):
            raise GoogleMailError("Google did not return a lasting token; try again")
        _write_private(
            token_file,
            {"refresh_token": tok["refresh_token"], "scope": SCOPE, "saved_at": _now()},
        )
        profile = http.get(f"{API}/profile", headers=_bearer(str(tok["access_token"])))
        return str(profile.json().get("emailAddress", "")) if profile.status_code == 200 else ""
    finally:
        if own:
            http.close()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class GmailInbox:
    """Reads mail through the Gmail API with the read-only token. Only GET requests."""

    def __init__(
        self,
        client: OAuthClient,
        token_file: Path,
        lookback_days: int = 90,
        http: httpx.Client | None = None,
    ) -> None:
        self.client = client
        self.token_file = token_file
        self.lookback_days = lookback_days
        self.http = http

    def _access_token(self, http: httpx.Client) -> str:
        if not self.token_file.exists():
            raise GoogleMailError("not signed in yet: run `uv run backtoit inbox --connect`")
        saved = json.loads(self.token_file.read_text("utf-8"))
        r = http.post(
            TOKEN_URL,
            data={
                "client_id": self.client.client_id,
                "client_secret": self.client.client_secret,
                "refresh_token": saved["refresh_token"],
                "grant_type": "refresh_token",
            },
        )
        if r.status_code != 200:
            raise GoogleMailError(
                "Google no longer accepts the sign-in (it may have expired or been removed);"
                " run `uv run backtoit inbox --connect` again"
            )
        tok = r.json()
        _check_scope(str(tok.get("scope", SCOPE)))
        return str(tok["access_token"])

    def messages(self, since: date) -> list[MailMessage]:
        since = max(since, datetime.now(UTC).date() - timedelta(days=self.lookback_days))
        own = self.http is None
        http = self.http or httpx.Client(timeout=30)
        try:
            headers = _bearer(self._access_token(http))
            ids: list[str] = []
            page: str | None = None
            while len(ids) < MAX_MESSAGES:
                params = {"q": f"after:{since:%Y/%m/%d} -in:sent -in:chats", "maxResults": "100"}
                if page:
                    params["pageToken"] = page
                r = http.get(f"{API}/messages", params=params, headers=headers)
                if r.status_code != 200:
                    raise GoogleMailError(f"Gmail search failed (HTTP {r.status_code})")
                body = r.json()
                ids += [str(m["id"]) for m in body.get("messages", [])]
                page = body.get("nextPageToken")
                if not page:
                    break
            out: list[MailMessage] = []
            for mid in ids[:MAX_MESSAGES]:
                r = http.get(f"{API}/messages/{mid}", params={"format": "raw"}, headers=headers)
                if r.status_code != 200:
                    continue
                raw = base64.urlsafe_b64decode(str(r.json().get("raw", "")) + "==")
                m = parse_message(raw)
                if m is not None:
                    out.append(m)
            return out
        finally:
            if own:
                http.close()
