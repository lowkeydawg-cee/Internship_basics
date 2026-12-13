"""The read-only inbox reader: replies move the tracker, fakes and doubts wait for you."""

from __future__ import annotations

import base64
import json
import urllib.parse
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.cli import main
from opportunity_atlas.mail.google import (
    API,
    SCOPE,
    TOKEN_URL,
    GmailInbox,
    GoogleMailError,
    OAuthClient,
    sign_in,
)
from opportunity_atlas.mail.messages import MailMessage, parse_message
from opportunity_atlas.mail.reader import Decision, ReplyKind, Tracked, classify, read_inbox
from opportunity_atlas.mail.settings import MailSettings, MailSettingsError, load_mail_settings
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
MAIL = ROOT / "demo/mail"
TOKEN = "test-token"
ICT = "u:eb28fa94de8528024f8b006ad361d672"  # ICT Support Internship 2027 (polytechnic)
GOV = "u:6002b387e8d4e8c61c353eae1f50d662"  # Government Digital Fellowship 2027
MASTERS = "u:5820e8ce92e8d1a99ca9f813dee5d628"
GLOBAL = "u:1a65633ec71cc3ea93b642cf7a49142d"
HEALTH = "u:2f6fcc695588745e522161e41798cdf9"
MECHA = "u:0e1e6ec0faf4eba4f1fd9b144a8adf95"
APPLIED = (ICT, GOV, MASTERS, GLOBAL, HEALTH, MECHA)


# --- what kind of reply ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("We are pleased to offer you a place in the programme.", ReplyKind.OFFER),
        ("Congratulations, you have been awarded the scholarship.", ReplyKind.OFFER),
        ("You have been selected for an interview next week.", ReplyKind.INTERVIEW),
        ("We would like to invite you to an interview on Zoom.", ReplyKind.INTERVIEW),
        ("Thank you for applying. Unfortunately you were not selected.", ReplyKind.REJECTION),
        ("We regret to inform you that the position has been filled.", ReplyKind.REJECTION),
        ("Malheureusement, votre candidature n'a pas été retenue.", ReplyKind.REJECTION),
        ("Please upload your transcripts to the portal.", ReplyKind.NEEDS_ACTION),
        ("Nous avons bien reçu votre candidature.", ReplyKind.RECEIVED),
        ("We have received your application.", ReplyKind.RECEIVED),
        ("Our office is closed on Friday.", ReplyKind.OTHER),
        # An offer that mentions the earlier interview is still an offer.
        ("Thank you for the interview. We are pleased to offer you the role.", ReplyKind.OFFER),
    ],
)
def test_reply_kinds(text: str, kind: ReplyKind) -> None:
    got, quote = classify(text, "")
    assert got is kind
    assert quote
    assert quote in " ".join(text.split())


def test_quoted_earlier_mail_is_ignored() -> None:
    m = parse_message((MAIL / "02-poly-interview.eml").read_bytes())
    assert m is not None
    assert "offered a place" not in m.text  # the student's own quoted words
    assert classify(m.text, m.subject)[0] is ReplyKind.INTERVIEW


# --- matching and safety -----------------------------------------------------------


def _msg(sender: str, subject: str, text: str, day: int = 1, name: str = "") -> MailMessage:
    return MailMessage(
        message_id=f"<{sender}{subject}{day}>",
        sender_name=name,
        sender=sender,
        subject=subject,
        received_at=datetime(2026, 12, day, tzinfo=UTC),
        text=text,
        links=(),
    )


def _t(oid: str, title: str, status: str = "applied") -> Tracked:
    return Tracked(oid, status, title, "Example Org", ("example.org",))


def test_offer_is_never_taken_back_by_itself() -> None:
    a = _t("a", "Data Internship", status="offer")
    m = _msg(
        "hr@example.org", "Data Internship", "Unfortunately your application was unsuccessful."
    )
    (f,) = read_inbox([m], [a])
    assert f.decision is Decision.REVIEW
    assert f.new_status == "rejected"


def test_two_listings_from_one_org_are_told_apart_by_title() -> None:
    a, b = _t("a", "Data Internship 2027"), _t("b", "Finance Fellowship 2027")
    sure = _msg("hr@example.org", "Finance Fellowship 2027", "We invite you to an interview.")
    (f,) = read_inbox([sure], [a, b])
    assert (f.opportunity_id, f.decision, f.new_status) == ("b", Decision.UPDATED, "interview")
    vague = _msg("hr@example.org", "Your application", "We invite you to an interview.", day=2)
    (g,) = read_inbox([vague], [a, b])
    assert g.decision is Decision.REVIEW
    assert g.also


def test_status_only_moves_forward_and_own_mail_is_skipped() -> None:
    a = _t("a", "Data Internship", status="interview")
    ack = _msg("hr@example.org", "Data Internship", "We have received your application.")
    mine = _msg("me@example.com", "Data Internship", "Unfortunately I cannot attend.", day=2)
    (f,) = read_inbox([ack, mine], [a], own_address="Me@Example.com")
    assert f.decision is Decision.NOTED
    assert f.new_status is None


def test_name_only_match_waits_for_you() -> None:
    a = _t("a", "Data Internship")
    m = _msg("someone@other.example", "Data Internship at Example Org", "Please send your ID.")
    (f,) = read_inbox([m], [a])
    assert f.decision is Decision.REVIEW
    assert any("only the name" in r for r in f.reasons)


def test_unrelated_mail_is_not_kept() -> None:
    m = _msg("news@shop.example", "Sale", "Unfortunately the sale ends today.")
    assert read_inbox([m], [_t("a", "Data Internship")]) == []


# --- Gmail through Google sign-in, read-only ----------------------------------------


CLIENT = OAuthClient("cid.apps.googleusercontent.com", "client-secret-value")


def _google(requests: list[httpx.Request], scope: str = SCOPE) -> httpx.Client:
    raw = base64.urlsafe_b64encode((MAIL / "05-scholars-rejection.eml").read_bytes()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        url = str(request.url)
        if url.startswith(TOKEN_URL):
            return httpx.Response(
                200,
                json={"access_token": "at", "refresh_token": "rt", "scope": scope},
            )
        if url.startswith(API + "/messages?"):
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        if url.startswith(API + "/messages/m1"):
            return httpx.Response(200, json={"raw": raw})
        if url.startswith(API + "/profile"):
            return httpx.Response(200, json={"emailAddress": "me@gmail.com"})
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _browser(follow: dict[str, str] | None = None) -> Any:
    """Pretend to be the student's browser: Google sends it back with a code."""

    def open_browser(url: str) -> None:
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        assert q["scope"] == SCOPE
        assert q["code_challenge_method"] == "S256"
        assert q["redirect_uri"].startswith("http://127.0.0.1:")
        back = {"state": q["state"], "code": "the-code", **(follow or {})}
        httpx.get(q["redirect_uri"] + "?" + urllib.parse.urlencode(back), timeout=5)

    return open_browser


def test_sign_in_keeps_only_a_private_read_only_token(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    token = tmp_path / "var/gmail-token.json"
    who = sign_in(CLIENT, token, http=_google(seen), open_browser=_browser(), timeout_seconds=10)
    assert who == "me@gmail.com"
    saved = json.loads(token.read_text("utf-8"))
    assert saved["refresh_token"] == "rt"
    assert "access_token" not in saved
    assert token.stat().st_mode & 0o777 == 0o600
    assert "client-secret-value" not in repr(CLIENT)


def test_sign_in_refuses_wider_permissions(tmp_path: Path) -> None:
    wide = SCOPE + " https://www.googleapis.com/auth/gmail.send"
    token = tmp_path / "token.json"
    with pytest.raises(GoogleMailError, match="different permissions"):
        sign_in(
            CLIENT, token, http=_google([], scope=wide), open_browser=_browser(), timeout_seconds=10
        )
    assert not token.exists()


def test_sign_in_with_a_wrong_state_is_ignored(tmp_path: Path) -> None:
    with pytest.raises(GoogleMailError, match="timed out"):
        sign_in(
            CLIENT,
            tmp_path / "t.json",
            http=_google([]),
            open_browser=_browser({"state": "forged"}),
            timeout_seconds=1,
        )


def test_gmail_inbox_only_reads(tmp_path: Path) -> None:
    token = tmp_path / "t.json"
    token.write_text(json.dumps({"refresh_token": "rt"}))
    seen: list[httpx.Request] = []
    inbox = GmailInbox(CLIENT, token, http=_google(seen))
    msgs = inbox.messages(since=datetime.now(UTC).date())
    assert [m.subject for m in msgs] == ["Global Graduate Fellowship 2027 - outcome"]
    api_calls = [r for r in seen if str(r.url).startswith(API)]
    assert api_calls
    assert {r.method for r in api_calls} == {"GET"}  # never send, modify, trash or delete
    assert all(r.headers["Authorization"] == "Bearer at" for r in api_calls)


def test_gmail_inbox_asks_to_sign_in_again(tmp_path: Path) -> None:
    with pytest.raises(GoogleMailError, match="--connect"):
        GmailInbox(CLIENT, tmp_path / "absent.json", http=_google([])).messages(
            since=date(2026, 12, 1)
        )


def test_mail_settings_and_client_file(tmp_path: Path) -> None:
    f = tmp_path / "mail.toml"
    f.write_text('[mail]\naddress = "me@gmail.com"\nlookback_days = 30\n')
    loaded = load_mail_settings(f)
    assert loaded is not None
    assert loaded.lookback_days == 30
    assert load_mail_settings(tmp_path / "absent.toml") is None
    with pytest.raises(MailSettingsError):
        MailSettings("not-an-address")
    with pytest.raises(GoogleMailError, match="not found"):
        OAuthClient.from_file(tmp_path / "absent.json")
    web = tmp_path / "web.json"
    web.write_text(json.dumps({"web": {"client_id": "x", "client_secret": "y"}}))
    with pytest.raises(GoogleMailError, match="Desktop app"):
        OAuthClient.from_file(web)


def test_private_mail_files_are_gitignored() -> None:
    ignored = (ROOT / ".gitignore").read_text("utf-8").splitlines()
    assert "config/mail.toml" in ignored
    assert "config/google-oauth-client.json" in ignored
    assert "var/" in ignored  # where the sign-in token lives


# --- the demo inbox, end to end ------------------------------------------------------


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("inbox") / "inbox.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    mp.setenv("ATLAS_MAIL_FILE", str(path.parent / "absent-mail.toml"))
    assert main(["seed-demo"]) == 0
    repo = SQLiteRepository(path)
    for oid in APPLIED:
        repo.set_application(oid, "applied")
    repo.close()
    yield path
    mp.undo()


def test_demo_inbox_updates_only_what_is_sure_and_safe(
    db: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inbox", "--from-folder", str(MAIL), "--json"]) == 0
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["inbox"]
    assert summary == {
        "read": 8,
        "matched": 7,
        "new": 7,
        "updated": 3,
        "review": 1,
        "suspicious": 1,
    }
    repo = SQLiteRepository(db)
    apps = {k: v.status for k, v in repo.applications().items()}
    assert apps[ICT] == "interview"
    assert apps[MASTERS] == "replied"  # they asked for documents
    assert apps[GLOBAL] == "rejected"
    assert apps[GOV] == "applied"  # "we received it" is not a reply
    assert apps[HEALTH] == "applied"  # the fake congratulations changed nothing
    assert apps[MECHA] == "applied"  # personal gmail address: you decide
    found = repo.mail_findings()
    assert all("Weekly" not in f.subject for f in found)  # unrelated mail is not kept
    fake = next(f for f in found if f.decision == "suspicious")
    assert any("imitates" in r for r in fake.reasons)
    assert any("money" in r for r in fake.reasons)
    repo.close()
    # Reading the same inbox again changes nothing.
    assert main(["inbox", "--from-folder", str(MAIL), "--json"]) == 0
    again = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["inbox"]
    assert again["new"] == 0
    assert again["updated"] == 0


def test_inbox_without_settings_explains_setup(
    db: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["inbox"]) == 2
    err = capsys.readouterr().err
    assert "--connect" in err
    assert "read-only" in err


def test_applied_tab_shows_inbox_and_lets_you_decide(db: Path) -> None:
    c = TestClient(create_app(db, csrf_token=TOKEN))
    page = c.get("/applications").text
    assert "From your inbox" in page
    assert "Looks fake: do not pay, reply or click" in page
    assert "Check these 1" in page
    assert "We are glad to invite you to an interview" in page
    repo = SQLiteRepository(db)
    pending = next(f for f in repo.mail_findings() if f.decision == "review")
    repo.close()
    bad = c.post(
        "/applications/inbox",
        data={"csrf": "wrong", "finding_id": pending.id, "action": "apply"},
        follow_redirects=False,
    )
    assert bad.status_code == 403
    ok = c.post(
        "/applications/inbox",
        data={"csrf": TOKEN, "finding_id": pending.id, "action": "apply"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    repo = SQLiteRepository(db)
    assert repo.applications()[MECHA].status == "interview"
    assert all(f.decision != "review" for f in repo.mail_findings())
    repo.close()
    again = c.post(
        "/applications/inbox",
        data={"csrf": TOKEN, "finding_id": pending.id, "action": "apply"},
        follow_redirects=False,
    )
    assert again.status_code == 404
    assert "Check these" not in c.get("/applications").text
