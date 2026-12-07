"""Command-line entry point: `atlas migrate|discover|list|review`.

Nothing here submits applications, sends mail or notifies anyone.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from opportunity_atlas.config import Settings
from opportunity_atlas.domain.models import ReviewStatus
from opportunity_atlas.domain.profile import CandidateProfile, load_profile
from opportunity_atlas.matching.eligibility import Eligibility, EligibilityResult
from opportunity_atlas.net.http import FetchError, FetchResult, PoliteHttpClient
from opportunity_atlas.observability import configure
from opportunity_atlas.pipeline.discover import Fetcher, run_discovery
from opportunity_atlas.sources import load_registry
from opportunity_atlas.storage import migrate
from opportunity_atlas.storage.repository import SQLiteRepository


@dataclass
class FixtureFetcher:
    """Serves saved fixtures by URL. Used for the offline demo and tests."""

    mapping: dict[str, Path]

    @classmethod
    def from_toml(cls, path: Path, root: Path) -> FixtureFetcher:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
        return cls({url: root / str(rel) for url, rel in raw.items()})

    def get(self, url: str, min_interval: float = 0.0) -> FetchResult:
        if url not in self.mapping:
            raise FetchError(f"no fixture for {url}")
        return FetchResult(url, url, 200, self.mapping[url].read_text("utf-8"), "text/plain")


def _cmd_migrate(args: argparse.Namespace, s: Settings) -> int:
    s.database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(s.database_path)
    ran = migrate.upgrade(conn) if args.direction == "up" else migrate.downgrade(conn, args.steps)
    print(json.dumps({"direction": args.direction, "versions": ran}))
    return 0


def _profile(s: Settings) -> CandidateProfile | None:
    if s.profile_file.exists():
        return load_profile(s.profile_file)
    print(f"note: no profile at {s.profile_file}; eligibility filters skipped", file=sys.stderr)
    return None


def _cmd_discover(args: argparse.Namespace, s: Settings) -> int:
    sources = load_registry(s.sources_file)
    profile = _profile(s)
    repo = SQLiteRepository(s.database_path)
    fetcher: Fetcher
    client: PoliteHttpClient | None = None
    if args.offline:
        fetcher = FixtureFetcher.from_toml(Path(args.fixtures), Path.cwd())
    else:
        client = PoliteHttpClient(
            s.user_agent, timeout=s.http_timeout_seconds, max_attempts=s.http_max_attempts
        )
        fetcher = client
    selected = [sources[args.source]] if args.source else list(sources.values())
    failed = 0
    try:
        for src in selected:
            run = run_discovery(src, fetcher, repo, profile=profile)
            failed += int(run.status.value == "failed")
            print(run.model_dump_json())
    finally:
        if client:
            client.close()
        repo.close()
    return 1 if failed else 0


def _cmd_list(args: argparse.Namespace, s: Settings) -> int:
    repo = SQLiteRepository(s.database_path)
    status = ReviewStatus(args.status) if args.status else None
    for o in repo.list_opportunities(status, include_closed=not args.open_only):
        elig = (
            EligibilityResult.model_validate_json(o.eligibility_json)
            if o.eligibility_json
            else None
        )
        if args.hide_blocked and elig and elig.outcome is Eligibility.BLOCKED:
            continue
        row = {
            "id": o.id,
            "status": o.status.value,
            "title": o.title,
            "organization": o.organization,
            "deadline": o.deadline.isoformat() if o.deadline else None,
            "url": o.canonical_url,
            "signals": [f"{x.severity.value}:{x.code}" for x in o.decision.signals],
            "uncertainties": list(o.uncertainties),
            "eligibility": elig.outcome.value if elig else None,
            "eligibility_findings": (
                [f"{f.outcome.value}:{f.rule}: {f.detail}" for f in elig.findings] if elig else []
            ),
            "closed": o.closed_at is not None,
        }
        print(json.dumps(row))
    repo.close()
    return 0


def _cmd_review(args: argparse.Namespace, s: Settings) -> int:
    repo = SQLiteRepository(s.database_path)
    try:
        repo.record_review(args.opportunity_id, args.action, args.actor, args.note)
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        repo.close()
    print(json.dumps({"id": args.opportunity_id, "action": args.action, "actor": args.actor}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="atlas")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate")
    m.add_argument("direction", choices=["up", "down"])
    m.add_argument("--steps", type=int, default=1)
    d = sub.add_parser("discover")
    d.add_argument("--source")
    d.add_argument("--offline", action="store_true", help="read saved fixtures, no network")
    d.add_argument("--fixtures", default="config/demo_fixtures.toml")
    ls = sub.add_parser("list")
    ls.add_argument("--status", choices=[x.value for x in ReviewStatus])
    ls.add_argument("--open-only", action="store_true", help="hide listings marked closed")
    ls.add_argument(
        "--hide-blocked", action="store_true", help="hide listings your profile is blocked from"
    )
    r = sub.add_parser("review", help="record an explicit human decision")
    r.add_argument("opportunity_id")
    r.add_argument("action", choices=["approve", "reject", "mark_uncertain"])
    r.add_argument("--actor", required=True)
    r.add_argument("--note")
    return p


def main(argv: list[str] | None = None) -> int:
    configure()
    args = build_parser().parse_args(argv)
    s = Settings.from_env()
    handler = {
        "migrate": _cmd_migrate,
        "discover": _cmd_discover,
        "list": _cmd_list,
        "review": _cmd_review,
    }[args.cmd]
    return handler(args, s)


if __name__ == "__main__":
    raise SystemExit(main())
