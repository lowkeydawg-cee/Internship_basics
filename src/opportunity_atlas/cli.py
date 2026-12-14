"""Command-line entry point: `backtoit migrate|discover|seed-demo|list|review|alerts|serve`.

Nothing here submits applications, sends mail, uploads documents or notifies anyone.
An approval only records that a human considers a listing ready for manual action.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import os
import socket
import sqlite3
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from opportunity_atlas.config import Settings
from opportunity_atlas.domain.models import ATS_KINDS, ReviewStatus, Source
from opportunity_atlas.domain.profile import CandidateProfile, load_profile
from opportunity_atlas.evaluation import LABELS_FILE, load_labels, missing_quotes, render, score
from opportunity_atlas.matching.eligibility import Eligibility, EligibilityResult
from opportunity_atlas.matching.opportunity_type import OpportunityType, classify
from opportunity_atlas.matching.rwanda import DEFAULT_FEED, RwandaRelevance
from opportunity_atlas.net.http import (
    AccessControlledError,
    FetchError,
    FetchResult,
    PoliteHttpClient,
    RateLimitedError,
    RobotsDisallowedError,
)
from opportunity_atlas.net.ssrf import SsrfGuard, allowlist_from
from opportunity_atlas.net.urls import registrable_domain
from opportunity_atlas.observability import configure
from opportunity_atlas.pipeline.derive import refresh_derived
from opportunity_atlas.pipeline.discover import Fetcher, run_discovery
from opportunity_atlas.sources import is_demo, load_registry
from opportunity_atlas.storage import migrate
from opportunity_atlas.storage.repository import SQLiteRepository

DEMO_RUNS = Path("config/demo_runs.toml")
# Repository root for a source checkout (src/opportunity_atlas/cli.py -> ../../..).
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEMO_PROFILE = Path("tests/fixtures/profile_demo.toml")


@dataclass
class FixtureFetcher:
    """Serves saved fixtures by URL. Used for the offline demo and tests.

    A mapping value starting with "!" simulates a fetch that never returns a page, so the
    offline demo can show every source-health state: "!robots" (robots.txt refuses),
    "!rate-limited" (429), "!access" (login required) and "!offline" (network failure).
    """

    mapping: dict[str, Path]
    simulated: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, raw: dict[str, object], root: Path) -> FixtureFetcher:
        files = {
            u: root / r for u, r in raw.items() if isinstance(r, str) and not r.startswith("!")
        }
        sims = {u: r for u, r in raw.items() if isinstance(r, str) and r.startswith("!")}
        return cls(files, sims)

    @classmethod
    def from_toml(cls, path: Path, root: Path) -> FixtureFetcher:
        with path.open("rb") as fh:
            return cls.from_mapping(tomllib.load(fh), root)

    def get(self, url: str, min_interval: float = 0.0, max_bytes: int = 0) -> FetchResult:
        sim = self.simulated.get(url)
        if sim == "!robots":
            raise RobotsDisallowedError(url)
        if sim == "!rate-limited":
            raise RateLimitedError(f"HTTP 429 at {url}")
        if sim == "!access":
            raise AccessControlledError(f"401 at {url}")
        if sim is not None:
            raise FetchError(f"simulated network failure at {url}")
        if url not in self.mapping:
            raise FetchError(f"no fixture for {url}")
        path = self.mapping[url]
        raw = path.read_bytes()
        if raw[:5] == b"%PDF-":
            return FetchResult(url, url, 200, "", "application/pdf", content=raw)
        kind = _FIXTURE_TYPES.get(path.suffix.lower(), "text/plain")
        return FetchResult(url, url, 200, raw.decode("utf-8", errors="replace"), kind, content=raw)


_FIXTURE_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".xml": "application/xml",
    ".json": "application/json",
}


def registry_domains(sources: dict[str, Source]) -> tuple[str, ...]:
    """Official domains of every authoritative source, for lookalike checks."""
    out: set[str] = set()
    for s in sources.values():
        if s.role.value == "authoritative":
            out.update(registrable_domain(d) for d in s.official_domains)
    return tuple(sorted(out))


def crawl_allowlist(sources: dict[str, Source]) -> tuple[str, ...]:
    """Hosts the live crawler may contact: each source's own host and official domains."""
    hosts: list[str] = []
    for s in sources.values():
        if s.url.host:
            hosts.append(s.url.host)
        if s.kind not in ATS_KINDS:
            hosts.extend(s.official_domains)
    return allowlist_from(hosts)


def _crawl(
    sources: dict[str, Source],
    selected: list[Source],
    fetcher: Fetcher,
    repo: SQLiteRepository,
    profile: CandidateProfile | None,
    as_of: date,
    expected_failures: frozenset[str] = frozenset(),
) -> int:
    """Crawl ``selected``; return how many runs failed unexpectedly."""
    failed = 0
    domains = registry_domains(sources)
    for src in selected:
        f: Fetcher = fetcher
        if src.render and isinstance(fetcher, PoliteHttpClient):
            from opportunity_atlas.net.browser import BrowserFetcher

            f = BrowserFetcher(fetcher, src, fetcher.user_agent)
        run = run_discovery(src, f, repo, today=as_of, profile=profile, registry_domains=domains)
        failed += int(run.status.value == "failed" and src.id not in expected_failures)
        print(run.model_dump_json())
        health = repo.health_history(src.id)
        if health and health[0].run_id == run.id:
            h = health[0]
            print(
                json.dumps(
                    {
                        "health": {
                            "source_id": h.source_id,
                            "state": h.state.value,
                            "closing_allowed": h.closing_allowed,
                            "reason": h.reason,
                        }
                    }
                )
            )
    stats = refresh_derived(repo, sources, profile, as_of)
    print(json.dumps({"derived": stats.__dict__}))
    return failed


def _use_project_root() -> None:
    """Relative paths (config/, demo/, var/) are relative to the repository root.

    Running `backtoit` from another folder used to crash with FileNotFoundError, so move to
    the checkout when the current folder is not one.
    """
    if Path("config/sources.toml").exists():
        return
    if (PROJECT_ROOT / "config/sources.toml").exists():
        print(f"note: using project folder {PROJECT_ROOT}", file=sys.stderr)
        os.chdir(PROJECT_ROOT)


def _cmd_migrate(args: argparse.Namespace, s: Settings) -> int:
    s.database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(s.database_path)
    ran = migrate.upgrade(conn) if args.direction == "up" else migrate.downgrade(conn, args.steps)
    print(json.dumps({"direction": args.direction, "versions": ran}))
    return 0


def _profile(path: Path) -> CandidateProfile | None:
    if path.exists():
        return load_profile(path)
    print(f"note: no profile at {path}; eligibility filters skipped", file=sys.stderr)
    return None


def _cmd_discover(args: argparse.Namespace, s: Settings) -> int:
    sources = load_registry(s.sources_file)
    profile = _profile(s.profile_file)
    repo = SQLiteRepository(s.database_path)
    fetcher: Fetcher
    client: PoliteHttpClient | None = None
    selected = [sources[args.source]] if args.source else list(sources.values())
    if args.offline:
        if not args.fixtures:
            print(
                "error: `discover --offline` needs --fixtures FILE (a URL -> saved file map).\n"
                "For the offline Rwanda demo run `backtoit seed-demo` instead.",
                file=sys.stderr,
            )
            repo.close()
            return 2
        offline = FixtureFetcher.from_toml(Path(args.fixtures), Path.cwd())
        skipped = [x.id for x in selected if str(x.url) not in offline.mapping]
        if skipped:
            print(f"note: no saved fixture for {', '.join(skipped)}; skipped", file=sys.stderr)
        selected = [x for x in selected if str(x.url) in offline.mapping]
        fetcher = offline
    else:
        client = PoliteHttpClient(
            s.user_agent,
            timeout=s.http_timeout_seconds,
            max_attempts=s.http_max_attempts,
            guard=SsrfGuard(crawl_allowlist(sources)),
        )
        fetcher = client
    try:
        failed = _crawl(sources, selected, fetcher, repo, profile, datetime.now(UTC).date())
    finally:
        if client:
            client.close()
        repo.close()
    return 1 if failed else 0


def _cmd_daily(args: argparse.Namespace, s: Settings) -> int:
    """One scheduled check of every enabled real source (never the fictional demo ones)."""
    sources = load_registry(s.sources_file)
    selected = [x for x in sources.values() if x.enabled and not is_demo(x.id)]
    if not selected:
        print("note: no real sources are enabled in the registry", file=sys.stderr)
        return 0
    profile = _profile(s.profile_file)
    s.database_path.parent.mkdir(parents=True, exist_ok=True)
    repo = SQLiteRepository(s.database_path)
    client = PoliteHttpClient(
        s.user_agent,
        timeout=s.http_timeout_seconds,
        max_attempts=s.http_max_attempts,
        guard=SsrfGuard(crawl_allowlist(sources)),
    )
    started = datetime.now(UTC)
    try:
        failed = _crawl(sources, selected, client, repo, profile, started.date())
    finally:
        client.close()
        repo.close()
    print(
        json.dumps(
            {
                "daily": {
                    "started_at": started.isoformat(timespec="seconds"),
                    "sources": len(selected),
                    "failed": failed,
                }
            }
        ),
        flush=True,
    )
    mail_file = Path(os.environ.get("ATLAS_MAIL_FILE", "config/mail.toml"))
    if mail_file.exists():
        # A mail problem is recorded on the Applied tab; it never fails the daily run.
        _cmd_inbox(
            argparse.Namespace(from_folder=None, json=True, connect=False, disconnect=False), s
        )
    # A source that is blocked or down is recorded in source health; the run itself
    # only fails when nothing could be checked at all.
    return 1 if failed == len(selected) else 0


def _cmd_inbox(args: argparse.Namespace, s: Settings) -> int:
    """Read your Gmail with Google's read-only permission and update the tracker."""
    from opportunity_atlas.mail.google import (
        REVOKE_HELP,
        GmailInbox,
        GoogleMailError,
        OAuthClient,
        sign_in,
    )
    from opportunity_atlas.mail.messages import FolderInbox, Inbox
    from opportunity_atlas.mail.service import check_inbox
    from opportunity_atlas.mail.settings import MailSettingsError, load_mail_settings

    own = ""
    inbox: Inbox
    if args.from_folder:
        inbox = FolderInbox(Path(args.from_folder))
    else:
        try:
            ms = load_mail_settings(Path(os.environ.get("ATLAS_MAIL_FILE", "config/mail.toml")))
        except MailSettingsError as exc:
            print(f"error: config/mail.toml: {exc}", file=sys.stderr)
            return 2
        if ms is None:
            print(
                'Mail is not set up yet. Follow "Replies from your inbox" in the README:\n'
                "copy config/mail.example.toml to config/mail.toml, save your Google\n"
                "Desktop OAuth client as config/google-oauth-client.json, then run\n"
                "`uv run backtoit inbox --connect` to sign in (read-only Gmail access).",
                file=sys.stderr,
            )
            return 2
        if args.disconnect:
            ms.token_file.unlink(missing_ok=True)
            print(f"Signed out on this computer. To remove access fully, visit {REVOKE_HELP}")
            return 0
        try:
            client = OAuthClient.from_file(ms.client_file)
            if args.connect:
                who = sign_in(client, ms.token_file)
                print(f"Connected{(' as ' + who) if who else ''} with read-only Gmail access.")
                return 0
        except GoogleMailError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        own = ms.address
        inbox = GmailInbox(client, ms.token_file, ms.lookback_days)
    sources = load_registry(s.sources_file, strict=False)
    s.database_path.parent.mkdir(parents=True, exist_ok=True)
    repo = SQLiteRepository(s.database_path)
    try:
        result = check_inbox(repo, inbox, sources, own_address=own)
    except (GoogleMailError, OSError) as exc:
        reason = str(exc) if isinstance(exc, GoogleMailError) else "Gmail could not be reached"
        repo.record_mail([], 0, reason)
        print(f"error: {reason}", file=sys.stderr)
        return 1
    finally:
        repo.close()
    print(json.dumps({"inbox": dataclasses.asdict(result)}), flush=True)
    if not args.json:
        print(
            f"Read {result.read} messages. {result.matched} are about your applications:"
            f" {result.updated} moved your tracker, {result.review} need you,"
            f" {result.suspicious} look fake. Open /applications to see them.",
            file=sys.stderr,
        )
    return 0


UNIT_NAME = "backtoit-daily"
WEB_UNIT = "backtoit-web"


def _stable_uv(found: str | None) -> str:
    """The uv command to write into a unit file.

    Inside `uv run`, uv from snap resolves to a versioned path such as
    /snap/astral-uv/1864/bin/uv, which disappears at the next snap refresh and
    would silently stop the timer. Use the stable /snap/bin/uv link instead.
    """
    if found and found.startswith("/snap/astral-uv/") and Path("/snap/bin/uv").exists():
        return "/snap/bin/uv"
    return found or "uv"


def _units(project: Path, uv: str, at: str) -> dict[str, str]:
    service = (
        "[Unit]\n"
        "Description=BackToIt daily check of real opportunity sources\n"
        "Wants=network-online.target\nAfter=network-online.target\n\n"
        "[Service]\nType=oneshot\n"
        f"WorkingDirectory={project}\n"
        f"ExecStart={uv} run backtoit daily\n"
        "Nice=10\n"
    )
    timer = (
        "[Unit]\nDescription=Run BackToIt once a day\n\n"
        f"[Timer]\nOnCalendar=*-*-* {at}:00\n"
        "Persistent=true\nRandomizedDelaySec=15min\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    web = (
        "[Unit]\n"
        "Description=BackToIt dashboard on this computer (http://127.0.0.1:8765)\n\n"
        "[Service]\n"
        f"WorkingDirectory={project}\n"
        f"ExecStart={uv} run backtoit serve --host 127.0.0.1 --port 8765\n"
        "Restart=on-failure\nRestartSec=10\n\n"
        "[Install]\nWantedBy=default.target\n"
    )
    return {
        f"{UNIT_NAME}.service": service,
        f"{UNIT_NAME}.timer": timer,
        f"{WEB_UNIT}.service": web,
    }


def _cmd_schedule(args: argparse.Namespace, s: Settings) -> int:
    """Show, install or remove a daily systemd user timer that runs `backtoit daily`."""
    import re
    import shutil
    import subprocess  # nosec B404 - fixed argument lists, no shell

    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", args.at):
        print("error: --at needs a time like 06:30 (24-hour clock)", file=sys.stderr)
        return 2
    uv = _stable_uv(shutil.which("uv"))
    units = _units(Path.cwd(), uv, args.at)
    target = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user"
    systemctl = shutil.which("systemctl")
    if args.uninstall:
        if systemctl:
            for unit in (f"{UNIT_NAME}.timer", f"{WEB_UNIT}.service"):
                subprocess.run(  # noqa: S603  # nosec B603
                    [systemctl, "--user", "disable", "--now", unit], check=False
                )
        for name in units:
            (target / name).unlink(missing_ok=True)
        print("Daily runs and the start-up dashboard are turned off.")
        return 0
    if not args.install:
        for name, text in units.items():
            print(f"# {target / name}\n{text}")
        print(
            "# Nothing was installed. Run `uv run backtoit schedule --install` to turn on\n"
            f"# daily runs at {args.at}, or add this cron line instead (crontab -e):\n"
            f"# {args.at[3:]} {args.at[:2]} * * * cd {Path.cwd()} && {uv} run backtoit daily"
        )
        return 0
    if not systemctl:
        print(
            "error: systemctl not found; use the cron line from `backtoit schedule`",
            file=sys.stderr,
        )
        return 2
    target.mkdir(parents=True, exist_ok=True)
    for name, text in units.items():
        (target / name).write_text(text, "utf-8")
    for cmd in (
        ["daemon-reload"],
        ["enable", "--now", f"{UNIT_NAME}.timer"],
        ["enable", "--now", f"{WEB_UNIT}.service"],
    ):
        done = subprocess.run([systemctl, "--user", *cmd], check=False)  # noqa: S603  # nosec B603
        if done.returncode != 0:
            print(f"error: systemctl --user {' '.join(cmd)} failed", file=sys.stderr)
            return 1
    print(
        f"Daily runs are on: every day at {args.at} (or at the next start-up if the laptop\n"
        f"was off). Check with: systemctl --user list-timers {UNIT_NAME}.timer\n"
        "The dashboard now starts with the laptop: http://127.0.0.1:8765\n"
        "Turn off with: uv run backtoit schedule --uninstall"
    )
    return 0


def _cmd_seed_demo(args: argparse.Namespace, s: Settings) -> int:
    """Offline demo: replay saved Rwanda fixtures over several crawl runs. No network."""
    with Path(args.runs).open("rb") as fh:
        plan = tomllib.load(fh)
    as_of = plan.get("as_of")
    if not isinstance(as_of, date):
        print("error: demo runs file needs a date `as_of`", file=sys.stderr)
        return 2
    sources = load_registry(s.sources_file)
    profile = _profile(s.profile_file if s.profile_file.exists() else Path(args.profile))
    s.database_path.parent.mkdir(parents=True, exist_ok=True)
    repo = SQLiteRepository(s.database_path)
    failed = 0
    try:
        for mapping in plan.get("run", []):
            fetcher = FixtureFetcher.from_mapping(mapping, Path.cwd())
            selected = [sources[sid] for sid in sources if str(sources[sid].url) in mapping]
            # Simulated outages in the demo plan are meant to fail; they are not errors.
            expected = frozenset(
                sid for sid in sources if str(sources[sid].url) in fetcher.simulated
            )
            failed += _crawl(sources, selected, fetcher, repo, profile, as_of, expected)
    finally:
        repo.close()
    return 1 if failed else 0


def _cmd_list(args: argparse.Namespace, s: Settings) -> int:
    repo = SQLiteRepository(s.database_path)
    status = ReviewStatus(args.status) if args.status else None
    feed = {c.value for c in DEFAULT_FEED}
    for o in repo.list_opportunities(status, include_closed=not args.open_only):
        if not args.include_international and o.relevance_category not in feed:
            continue
        elig = (
            EligibilityResult.model_validate_json(o.eligibility_json)
            if o.eligibility_json
            else None
        )
        if args.hide_blocked and elig and elig.outcome is Eligibility.BLOCKED:
            continue
        kind = classify(o.candidate)
        if args.type and kind.type.value != args.type:
            continue
        row = {
            "id": o.id,
            "status": o.status.value,
            "title": o.title,
            "organization": o.organization,
            "source_id": o.source_id,
            "rwanda_relevance": o.relevance_category,
            "type": kind.type.value,
            "deadline": o.deadline.isoformat() if o.deadline else None,
            "url": o.canonical_url,
            "signals": [f"{x.severity.value}:{x.code}" for x in o.decision.signals],
            "uncertainties": list(o.uncertainties),
            "eligibility": elig.outcome.value if elig else None,
            "eligibility_findings": (
                [f"{f.outcome.value}:{f.rule}: {f.detail}" for f in elig.findings] if elig else []
            ),
            "cross_check_required": o.cross_check_required,
            "closed": o.closed_at is not None,
        }
        print(json.dumps(row))
    repo.close()
    return 0


def _cmd_eval(args: argparse.Namespace, s: Settings) -> int:
    """Score BackToIt against the hand-written answers in eval/labels.toml.

    By default this replays the saved snapshots into a throwaway database (offline, the
    same as `seed-demo`), so the score does not depend on what your own database holds.
    """
    labels = load_labels(Path(args.labels))
    problems = missing_quotes(labels)
    if problems:
        print("error: some answers have no quote, or a quote that is not on its page:")
        for p in problems:
            print(f"  - {p}")
        return 2
    with tempfile.TemporaryDirectory(prefix="backtoit-eval-") as tmp:
        if args.use_db:
            db = s.database_path
        else:
            db = Path(tmp) / "eval.db"
            seed = argparse.Namespace(runs=str(DEMO_RUNS), profile=str(DEMO_PROFILE))
            # The replay prints a line per crawl run; only the scorecard belongs on stdout.
            with contextlib.redirect_stdout(io.StringIO()):
                seeded = _cmd_seed_demo(seed, dataclasses.replace(s, database_path=db))
            if seeded != 0:
                print("error: replaying the saved snapshots failed", file=sys.stderr)
                return 2
        repo = SQLiteRepository(db)
        try:
            real = [o for o in repo.list_opportunities() if not is_demo(o.source_id)]
        finally:
            repo.close()
    card = score(labels, real)
    print(json.dumps(card.to_json(), indent=2) if args.json else render(card))
    return 0


def _cmd_alerts(args: argparse.Namespace, s: Settings) -> int:
    """Deadlines within 7 days and new matches, for the confirmed profile.

    Prints them. ``--ics FILE`` also writes a calendar file with reminders 7 and 2 days
    before each deadline. ``--push`` sends each alert not sent before to the phone, if
    phone alerts are on (public listing details only).
    """
    from opportunity_atlas.alerts import calendar, compute_alerts, digest
    from opportunity_atlas.domain.profile import CandidateProfile
    from opportunity_atlas.matching.cv_match import match_all

    repo = SQLiteRepository(s.database_path)
    try:
        cv = repo.latest_cv()
        opps = repo.list_opportunities()
        marks = repo.alert_marks()
    finally:
        repo.close()
    if not cv or not cv.get("confirmed_profile_json"):
        print(
            "No confirmed profile yet. Open the dashboard, upload your CV and confirm it.",
            file=sys.stderr,
        )
        return 1
    profile = CandidateProfile.model_validate_json(str(cv["confirmed_profile_json"]))
    dates = [o.derived_as_of for o in opps if o.derived_as_of]
    as_of = max(dates) if dates else datetime.now(UTC).date()
    results = match_all(opps, profile, as_of)
    alerts = compute_alerts(results, marks)
    if args.json:
        for a in alerts:
            print(
                json.dumps(
                    {
                        "kind": a.kind.value,
                        "headline": a.headline,
                        "opportunity_id": a.opportunity_id,
                        "title": a.title,
                        "organization": a.organization,
                        "deadline": a.deadline.isoformat() if a.deadline else None,
                        "days_left": a.days_left,
                        "score": a.score,
                    }
                )
            )
    else:
        print(digest(alerts))
    if args.ics:
        links = {o.id: o.canonical_url for o in opps}
        Path(args.ics).write_text(calendar(results, links), encoding="utf-8")
        print(f"Calendar file written to {args.ics}. Import it into your calendar app.")
    if args.push:
        from opportunity_atlas.notify import PhoneAlertError, http_poster, push_alerts
        from opportunity_atlas.web.app import _safe_link

        repo = SQLiteRepository(s.database_path)
        try:
            phone = repo.phone_settings()
            pushed = repo.alert_pushes()
            if not phone or not phone[2]:
                print(
                    "Phone alerts are off. Turn them on in the dashboard under Alerts.",
                    file=sys.stderr,
                )
                return 1
            today = max(as_of, datetime.now(UTC).date())
            real = [o for o in opps if not is_demo(o.source_id)]  # demo never goes to a phone
            live = compute_alerts(match_all(real, profile, today), marks)
            push_links = {o.id: _safe_link(o.candidate.apply_url.value) for o in opps}
            try:
                sent = push_alerts(live, pushed, push_links, phone[0], phone[1], http_poster())
            except PhoneAlertError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
            repo.record_pushes(sent)
        finally:
            repo.close()
        print(f"Sent {len(sent)} alert{'s' if len(sent) != 1 else ''} to your phone.")
    return 0


def _cmd_review(args: argparse.Namespace, s: Settings) -> int:
    from opportunity_atlas.web.app import _snapshot

    repo = SQLiteRepository(s.database_path)
    try:
        o = repo.get(args.opportunity_id)
        if o is None:
            raise KeyError(args.opportunity_id)
        snap = _snapshot(o, repo.list_documents(o.id))
        digest = repo.record_review(
            args.opportunity_id, args.action, args.actor, args.note, snapshot_json=snap
        )
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        repo.close()
    print(
        json.dumps(
            {
                "id": args.opportunity_id,
                "action": args.action,
                "actor": args.actor,
                "snapshot_sha256": digest,
            }
        )
    )
    return 0


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _cmd_serve(args: argparse.Namespace, s: Settings) -> int:
    import uvicorn

    from opportunity_atlas.web.app import create_app

    host = args.host
    if host not in {"127.0.0.1", "localhost", "::1"} and not args.allow_remote:
        print(
            "error: the review page binds to localhost only; pass --allow-remote to override",
            file=sys.stderr,
        )
        return 2
    if not s.database_path.exists():
        print(
            "note: no database yet; run `backtoit seed-demo` first to see the demo listings",
            file=sys.stderr,
        )
    if _port_in_use(host, args.port):
        print(
            f"error: port {args.port} is already in use, probably by an `backtoit serve` you\n"
            f"started earlier. Open http://{host}:{args.port}/review, or stop the other one\n"
            f"with Ctrl+C in its terminal, or run: backtoit serve --port {args.port + 1}",
            file=sys.stderr,
        )
        return 2
    shown = f"[{host}]" if ":" in host else host
    print(
        f"Dashboard: http://{shown}:{args.port}/dashboard  "
        f"(review page: /review; press Ctrl+C to stop)",
        flush=True,
    )
    uvicorn.run(
        create_app(s.database_path, show_demo=args.demo, push_every_seconds=3600),
        host=host,
        port=args.port,
        log_level="warning",
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="backtoit")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate")
    m.add_argument("direction", choices=["up", "down"])
    m.add_argument("--steps", type=int, default=1)
    d = sub.add_parser("discover")
    d.add_argument("--source")
    d.add_argument("--offline", action="store_true", help="read saved fixtures, no network")
    d.add_argument(
        "--fixtures",
        help="offline only: TOML map of URL -> saved file, e.g. "
        "tests/fixtures/legacy_demo_fixtures.toml with ATLAS_SOURCES_FILE="
        "tests/fixtures/legacy_sources.toml",
    )
    sd = sub.add_parser("seed-demo", help="offline Rwanda demo over saved fixtures")
    sd.add_argument("--runs", default=str(DEMO_RUNS))
    sd.add_argument("--profile", default=str(DEMO_PROFILE))
    ls = sub.add_parser("list")
    ls.add_argument("--status", choices=[x.value for x in ReviewStatus])
    ls.add_argument("--open-only", action="store_true", help="hide listings marked closed")
    ls.add_argument(
        "--type",
        choices=[t.value for t in OpportunityType],
        help="only one kind: academic (for students), professional (for graduates), …",
    )
    ls.add_argument(
        "--hide-blocked", action="store_true", help="hide listings your profile is blocked from"
    )
    ls.add_argument(
        "--include-international",
        action="store_true",
        help=f"also show '{RwandaRelevance.GENERAL_INTERNATIONAL.value}' listings",
    )
    r = sub.add_parser("review", help="record an explicit human decision")
    r.add_argument("opportunity_id")
    r.add_argument("action", choices=["approve", "reject", "mark_uncertain"])
    r.add_argument("--actor", required=True)
    r.add_argument("--note")
    al = sub.add_parser(
        "alerts", help="deadlines within 7 days and new matches; --push sends them to your phone"
    )
    al.add_argument("--json", action="store_true", help="one JSON object per alert")
    al.add_argument("--ics", metavar="FILE", help="also write a calendar file with reminders")
    al.add_argument(
        "--push",
        action="store_true",
        help="send alerts not sent before to your phone (turn phone alerts on in the dashboard)",
    )
    ev = sub.add_parser("eval", help="score BackToIt against hand-checked answers (eval set)")
    ev.add_argument("--labels", default=str(LABELS_FILE))
    ev.add_argument("--json", action="store_true", help="machine-readable scorecard")
    ev.add_argument(
        "--use-db",
        action="store_true",
        help="score your own database instead of a fresh replay of the saved snapshots",
    )
    sv = sub.add_parser("serve", help="offline review page at /review (localhost)")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--allow-remote", action="store_true")
    sv.add_argument("--demo", action="store_true", help="show fictional demo listings too")
    sub.add_parser("daily", help="check every enabled real source once (for a daily timer)")
    ib = sub.add_parser("inbox", help="read your Gmail (read-only) and track who replied")
    ib.add_argument("--from-folder", help="read .eml files from a folder instead (demo/mail)")
    ib.add_argument("--json", action="store_true", help="only print the JSON summary")
    ibx = ib.add_mutually_exclusive_group()
    ibx.add_argument("--connect", action="store_true", help="sign in with Google (read-only)")
    ibx.add_argument("--disconnect", action="store_true", help="forget the sign-in here")
    sc = sub.add_parser("schedule", help="show or install a daily timer for `backtoit daily`")
    sc.add_argument("--at", default="06:00", help="time of day, 24-hour clock (default 06:00)")
    act = sc.add_mutually_exclusive_group()
    act.add_argument("--install", action="store_true", help="install and start the timer")
    act.add_argument("--uninstall", action="store_true", help="stop and remove the timer")
    return p


def main(argv: list[str] | None = None) -> int:
    configure()
    args = build_parser().parse_args(argv)
    _use_project_root()
    s = Settings.from_env()
    handler = {
        "migrate": _cmd_migrate,
        "discover": _cmd_discover,
        "seed-demo": _cmd_seed_demo,
        "list": _cmd_list,
        "review": _cmd_review,
        "alerts": _cmd_alerts,
        "eval": _cmd_eval,
        "serve": _cmd_serve,
        "daily": _cmd_daily,
        "schedule": _cmd_schedule,
        "inbox": _cmd_inbox,
    }[args.cmd]
    try:
        return handler(args, s)
    except FileNotFoundError as exc:
        print(
            f"error: file not found: {exc.filename}. Run backtoit from the project folder "
            "(the one with pyproject.toml) after `git pull` and `uv sync`.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
