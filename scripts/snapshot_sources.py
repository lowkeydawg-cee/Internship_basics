"""Save raw copies of candidate source pages for offline fixtures (run on a machine
that can reach the sites, such as the maintainer's laptop).

    uv run python scripts/snapshot_sources.py                 # every non-backup candidate
    uv run python scripts/snapshot_sources.py --only rw-nisr-jobs rw-undp-jobs
    uv run python scripts/snapshot_sources.py --backups       # include the backups

For each candidate it:
1. reads robots.txt first and skips the page if robots.txt disallows our user agent;
2. waits at least 10 seconds between requests to the same host;
3. saves the page bytes as served to demo/real/candidates/<id>.<ext>, plus robots.txt;
4. notes whether the page looks like an empty JavaScript shell (needs a browser);
5. appends a row to demo/real/candidates/FETCHED.md and writes report.json.

It never logs in, submits forms, follows links beyond redirects, or fetches more than
one page per candidate. Snapshots are untrusted data, not authoritative facts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

from opportunity_atlas.config import Settings
from opportunity_atlas.net.policy import RobotsPolicy

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "demo/real/candidates"
MAX_BYTES = 5_000_000
DELAY = 10.0


def _visible_text_chars(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    return len(re.sub(r"\s+", " ", soup.get_text(" ")).strip())


def _ext(content_type: str) -> str:
    ct = content_type.lower()
    if "pdf" in ct:
        return "pdf"
    if "xml" in ct or "rss" in ct:
        return "xml"
    if "json" in ct:
        return "json"
    return "html"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", nargs="*", help="candidate ids to fetch")
    ap.add_argument("--backups", action="store_true", help="also fetch backup candidates")
    ap.add_argument("--list", default=str(ROOT / "config/candidate_sources.toml"))
    args = ap.parse_args(argv)

    with Path(args.list).open("rb") as fh:
        candidates = tomllib.load(fh)["candidate"]
    if args.only:
        candidates = [c for c in candidates if c["id"] in set(args.only)]
    elif not args.backups:
        candidates = [c for c in candidates if not c.get("backup")]

    ua = Settings.from_env().user_agent
    OUT.mkdir(parents=True, exist_ok=True)
    last_hit: dict[str, float] = {}
    rows: list[dict[str, object]] = []

    with httpx.Client(
        headers={"User-Agent": ua}, follow_redirects=True, timeout=30.0, max_redirects=5
    ) as client:

        def polite_get(url: str) -> httpx.Response:
            host = urlsplit(url).hostname or ""
            wait = DELAY - (time.monotonic() - last_hit.get(host, -DELAY))
            if wait > 0:
                time.sleep(wait)
            last_hit[host] = time.monotonic()
            return client.get(url)

        robots_text: dict[str, tuple[int, str]] = {}

        def fetch_robots(robots_url: str) -> tuple[int, str]:
            # A network error propagates, so the policy treats the site as disallowed.
            if robots_url not in robots_text:
                try:
                    r = polite_get(robots_url)
                except httpx.HTTPError as exc:
                    robots_text[robots_url] = (0, f"# fetch failed: {type(exc).__name__}\n")
                    raise
                robots_text[robots_url] = (r.status_code, r.text[:500_000])
            return robots_text[robots_url]

        policy = RobotsPolicy(ua, fetch_robots)
        for c in candidates:
            url = str(c["url"])
            row: dict[str, object] = {"id": c["id"], "url": url}
            parts = urlsplit(url)
            robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
            try:
                allowed = policy.allowed(url)
            except Exception as exc:  # a broken robots.txt never blocks the report
                allowed, row["robots_error"] = False, type(exc).__name__
            status, text = robots_text.get(robots_url, (0, ""))
            (OUT / f"{c['id']}_robots.txt").write_text(text, "utf-8")
            row["robots_status"] = status
            row["robots_allows"] = allowed
            if not allowed:
                why = "could not be read" if status in (0, *range(500, 600)) else "disallows it"
                row["result"] = f"skipped: robots.txt {why}"
                rows.append(row)
                print(f"SKIP  {c['id']}: robots.txt {why} ({url})", flush=True)
                continue
            try:
                resp = polite_get(url)
            except httpx.HTTPError as exc:
                row["result"] = f"failed: {type(exc).__name__}"
                rows.append(row)
                print(f"FAIL  {c['id']}: {type(exc).__name__}", flush=True)
                continue
            body = resp.content[:MAX_BYTES]
            ctype = resp.headers.get("content-type", "")
            name = f"{c['id']}.{_ext(ctype)}"
            (OUT / name).write_bytes(body)
            chars = _visible_text_chars(resp.text) if name.endswith(".html") else None
            row |= {
                "file": name,
                "http": resp.status_code,
                "final_url": str(resp.url),
                "content_type": ctype,
                "bytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
                "visible_text_chars": chars,
                "needs_browser": chars is not None and chars < 400,
                "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "result": "saved" if resp.status_code == 200 else f"http {resp.status_code}",
            }
            rows.append(row)
            flag = " (looks like a JavaScript shell)" if row["needs_browser"] else ""
            print(f"OK    {c['id']}: HTTP {resp.status_code}, {len(body)} bytes{flag}", flush=True)

    (OUT / "report.json").write_text(json.dumps(rows, indent=1), "utf-8")
    log = OUT / "FETCHED.md"
    if not log.exists():
        log.write_text(
            "# Candidate source pages\n\n"
            f"User agent `{ua}`; robots.txt read first; {DELAY:.0f} s between requests "
            "per host. Untrusted snapshots for offline fixtures.\n\n"
            "| File | URL | HTTP | Final URL | Bytes | Needs browser | Fetched (UTC) |\n"
            "|---|---|---|---|---|---|---|\n",
            "utf-8",
        )
    with log.open("a", encoding="utf-8") as out:
        for r in rows:
            out.write(
                f"| {r.get('file', '-')} | {r['url']} | {r.get('http', r['result'])} | "
                f"{r.get('final_url', '-')} | {r.get('bytes', '-')} | "
                f"{'yes' if r.get('needs_browser') else 'no'} | {r.get('fetched_at', '-')} |\n"
            )
    saved = sum(1 for r in rows if r["result"] == "saved")
    print(f"\n{saved} of {len(rows)} pages saved to {OUT.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
