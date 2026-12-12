"""The read-only inbox reader: replies move the tracker, fakes and doubts wait for you."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from opportunity_atlas.cli import main
from opportunity_atlas.mail.messages import ImapInbox, MailMessage, parse_message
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


# --- reading Gmail stays read-only -------------------------------------------------


class FakeImap:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.raw = (MAIL / "05-scholars-rejection.eml").read_bytes()

    def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        self.calls.append(("login", user))
        return "OK", []

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        self.calls.append(("select", folder, readonly))
        return "OK", [b"1"]

    def uid(self, command: str, *args: str) -> tuple[str, list[Any]]:
        self.calls.append(("uid", command, *args))
        if command == "SEARCH":
            return "OK", [b"7"]
        return "OK", [(b"7 (BODY[] {10}", self.raw), b")"]

    def logout(self) -> None:
        self.calls.append(("logout",))


def test_imap_is_examined_read_only_with_peek() -> None:
    fake = FakeImap()
    settings = MailSettings("me@gmail.com", "abcdefghijklmnop")
    msgs = ImapInbox(settings, connect=lambda h, p: fake).messages(since=date(2026, 12, 1))  # type: ignore[arg-type, return-value]
    assert [m.subject for m in msgs] == ["Global Graduate Fellowship 2027 - outcome"]
    assert ("select", "INBOX", True) in fake.calls
    fetches = [c for c in fake.calls if c[:2] == ("uid", "FETCH")]
    assert fetches
    assert all("BODY.PEEK[]" in c[3] for c in fetches)
    commands = {c[1] for c in fake.calls if c[0] == "uid"}
    assert commands == {"SEARCH", "FETCH"}  # never STORE, COPY, MOVE or EXPUNGE
    assert fake.calls[-1] == ("logout",)


def test_mail_settings_keep_the_password_secret(tmp_path: Path) -> None:
    s = MailSettings("me@gmail.com", "abcdefghijklmnop")
    assert "abcdefghijklmnop" not in repr(s)
    with pytest.raises(MailSettingsError):
        MailSettings("me@gmail.com", "short")
    with pytest.raises(MailSettingsError):
        MailSettings("me@gmail.com", "abcdefghijklmnop", host="imap.evil.example")
    f = tmp_path / "mail.toml"
    f.write_text('[mail]\naddress = "me@gmail.com"\napp_password = "abcd efgh ijkl mnop"\n')
    loaded = load_mail_settings(f, env={})
    assert loaded is not None
    assert loaded.app_password == "abcdefghijklmnop"
    assert load_mail_settings(tmp_path / "absent.toml", env={}) is None
    from_env = load_mail_settings(
        f, env={"ATLAS_MAIL_ADDRESS": "x@gmail.com", "ATLAS_MAIL_APP_PASSWORD": "q" * 16}
    )
    assert from_env is not None
    assert from_env.address == "x@gmail.com"


def test_real_mail_file_is_gitignored() -> None:
    assert "config/mail.toml" in (ROOT / ".gitignore").read_text("utf-8").splitlines()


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
    mp.delenv("ATLAS_MAIL_APP_PASSWORD", raising=False)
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
    assert "myaccount.google.com/apppasswords" in err
    assert "2-Step Verification" in err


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
