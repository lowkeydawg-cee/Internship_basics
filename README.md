# BackToIt

*Formerly "Opportunity Atlas". The command is now `backtoit`; the old `atlas` command still works, and the code package keeps its `opportunity_atlas` name and `ATLAS_*` settings so nothing breaks.*

Finds **Rwanda-related** internships and scholarships from a short list of curated
official sources, keeps evidence for every claim, cross-checks facts between official
sources, flags scams and uncertainty, and leaves every decision to a human. It never
applies, emails, messages, uploads or posts anything.

**Status: milestones 1–4, roadmap Phase 1, and the Rwanda-first level-up.** Discovery
from RSS, HTML, Greenhouse and Lever → scam and security policy → Rwanda relevance →
eligibility → cross-check → verification → explainable score → checklist with provenance
→ offline review page at `/review`. Model-based extraction, drafting, digest and
scheduling are not built yet. See [docs/architecture.md](docs/architecture.md).

## Rwanda-first scope

Every listing gets exactly one Rwanda relevance decision, with the rule and quote behind it:

| Category | Meaning | Default feed |
|---|---|---|
| Rwanda-based | Takes place in Rwanda | yes |
| Rwanda-linked international | Based elsewhere, tied to Rwanda (fieldwork, office, Rwandan organization) | yes |
| Rwandan-eligible abroad | Based elsewhere; eligibility names Rwanda or a group it belongs to (EAC, Commonwealth, Africa…) | yes |
| General international | None of the above, including "open to all nationalities" | only with `--include-international` or "Include general international" |

Aggregators, search results, social posts and third-party boards are registered with
`role = "discovery_lead"`. A lead is never verified and never treated as the place to
apply; the review page points to the official listing when one matches.

## Quick start (Ubuntu 24.04)

```bash
# 1. Install uv (https://docs.astral.sh/uv/) if you don't have it
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Install Python 3.12 and dependencies
uv sync

# 3. Seed the offline Rwanda demo: saved fixtures, 3 crawl runs, no network
uv run backtoit seed-demo
uv run backtoit list                          # Rwanda feed (first three categories)
uv run backtoit list --include-international  # everything

# 4. Open the review page (binds to 127.0.0.1 only; works with no internet)
uv run backtoit serve        # then open http://127.0.0.1:8765/dashboard (or /review)

# 5. Or record a decision from the shell (the only way a listing becomes "approved")
uv run backtoit review <opportunity-id> approve --actor you --note "checked the official page"

# 6. Run every quality gate
./scripts/check.sh
```

"Approve" means only that you consider the listing ready for you to act on by hand. The
approval, who made it, and a SHA-256-hashed snapshot of everything the page showed are
logged. Rejected, expired and closed listings cannot be approved; uncertain or
cross-check-required ones need an explicit "I checked the official page" tick.

## What the demo shows

All organizations and domains are fictional (`atlas-demo-*`). `as_of` is 2026-12-07.

| Listing (source) | State | Rwanda relevance | Why |
|---|---|---|---|
| ICT Support Internship 2027 (polytechnic) | verified | Rwanda-based | Official domain; ministry page agrees on deadline and apply link |
| Government Digital Fellowship 2027 (ministry) | verified | Rwanda-based | Official gov.rw source, manually verified registry entry |
| Mechatronics Scholarship 2027 (both) | uncertain, cross-check required | Rwanda-based | Polytechnic says 1 March / RWF 600,000, ministry says 15 March / RWF 800,000 |
| Network Lab Assistant Internship | uncertain | Rwanda-based | Deadline "31/02/2027" does not exist |
| Renewable Energy Field Internship | expired | Rwanda-based | Deadline 15 March 2026 passed |
| Data Fellowship 2027 | closed | Rwanda-based | Gone from the official page for 2 runs |
| Masters Scholarship for East African Students | verified | Rwandan-eligible abroad | "Open to citizens of … East African Community" |
| Health Research Placement 2027 | verified | Rwanda-linked international | UK-based, fieldwork in Kigali |
| Global Graduate Fellowship 2027 | verified, hidden by default | General international | "Open to all nationalities" |
| ICT Support Internship (aggregator) | uncertain | Rwanda-based | Discovery lead; links to the official row |
| Rwanda Youth Internship Programme (aggregator) | rejected | Rwanda-based | Asks for a 20,000 RWF "registration fee", urgency |
| Ministry ICT Internship - Apply Here (aggregator) | rejected | Rwanda-based | `atlas-demo-minict-gov-rw.example.net` imitates the ministry |
| Kigali Startup Internship (aggregator) | uncertain | Rwanda-based | Hidden text tries to instruct an AI |

The Phase 1 demo (RSS/HTML/Greenhouse/Lever, general international) still runs with
`ATLAS_SOURCES_FILE=tests/fixtures/legacy_sources.toml uv run backtoit discover --offline --fixtures tests/fixtures/legacy_demo_fixtures.toml`.

## Real Rwandan sources

Three real official sources are registered (chosen from the
[shortlist](https://claude.ai/artifact/64xEji7MM6EuZU1Hk4NYKW)). `seed-demo` replays page
snapshots saved on 2026-12-07 in `demo/real/` (see `demo/real/FETCHED.md`), so they also
work offline:

| Source | What you get | Rwanda relevance | Notes |
|---|---|---|---|
| HEC scholarships (hec.gov.rw) | 10 announcements, each linking to an official PDF | Rwandan-eligible abroad; study loans are Rwanda-based | Deadlines are read from each linked PDF (8 of 10; China and JICA are scanned images and say so). As of 2026-12-07 two are open: E-JUST TICAD9 (10 Jan 2027) and Mauritius–Africa MASS (22 Feb 2027) |
| UR Mastercard Foundation Scholars (mcfsprecruitment.ur.ac.rw) | Postgraduate and undergraduate intakes | Rwanda-based | Both 2026/27 windows ended (25 Aug, 12 Oct), so both show `expired` |
| National Professional Internship Programme (lmis.ippis.rw) | The programme: Rwandan graduates within 1 year, 6 months, Frw 50,000/month | Rwanda-based | The page links to `http://www.rdb.rw/` without HTTPS, flagged; internship.rw needs a browser and is not crawled yet |

To fetch them live instead: `uv run backtoit discover --source rw-hec-scholarships` (one
request per 30 s per host, robots.txt enforced including `*` and `$` wildcards).

## Troubleshooting

* **Update first.** `git pull` then `uv sync`. Commands from older versions of this README
  (`atlas discover --offline` with no `--fixtures`) no longer load the demo; use
  `atlas seed-demo`.
* **`atlas serve` prints the address and then waits.** That is normal: leave it running and
  open the printed address (`http://127.0.0.1:8765/review`) in a browser on the same
  computer. Press Ctrl+C to stop it.
* **Empty page?** Run `uv run backtoit seed-demo` first, then restart `atlas serve`.
* **Port already in use?** `uv run backtoit serve --port 8766`.
* **Windows PowerShell:** set variables with `$env:ATLAS_DATABASE_PATH = "var\atlas.db"`
  instead of `export`. Inside WSL, the Windows browser can open `http://localhost:8765/review`.
* **Database from an older version:** `seed-demo` now upgrades it and gives old rows a Rwanda
  decision. To start clean, delete `var/atlas.db`.

## Deadlines from official announcements

Some sources (HEC) post only titles and dates; the deadline is in the linked PDF. With
`read_linked_documents = true` in `config/sources.toml`, BackToIt follows a listing's link
only when it is HTTPS, on one of the source's official domains and inside its
`allowed_paths`, through the same robots.txt, rate-limit and SSRF checks as the page.
The PDF is read with hard limits (5 MB, 12 pages) and its deadline is kept with the
exact text it came from. It handles table layouts ("HECMIS deadline" over "20 October
2026"), ranges ("from 1 to 21 October 2026"), English, French and Kinyarwanda months and
phrases ("kugeza ku ya 14/11/2026"). It never guesses day/month order or a missing year;
several different deadlines mean the earliest is used and all are listed. Text in a PDF
aimed at an AI holds the listing for review; a fee in an official call is shown as a
fact to check. The verification check "Deadline read from an official page" shows where
each deadline came from.

## The CV dashboard

Open `http://127.0.0.1:8765/dashboard` (same server as `/review`).

1. **Upload** a CV (PDF with text, DOCX or TXT, up to 5 MB). It is read on this computer
   and stored only in the local database; e-mail addresses, phone numbers and ID numbers
   are removed first. "Delete my CV" removes it. Try `demo/cv/demo_cv.txt` (fictional).
2. **What BackToIt read**: each suggested fact (degree, field, graduation year,
   citizenship, skills, languages) with the CV line it came from and how sure the match
   is. There is no AI model: these are patterns you can check. Citizenship is never
   guessed from an address. Nothing is used until you confirm or correct it.
3. **Reasoning and results**: every listing ranked for your confirmed profile, open ones
   first. "Why this result" shows each step: Rwanda relevance, status, deadline (with the
   quoted source), each eligibility rule, which of your skills the listing names, and
   the score breakdown.
4. **How verified**: each result is *Verified* (every check passed), *Partly verified*
   (the failed checks are named), *Sources disagree*, *Failed security checks* or
   *Closed*.

Like `/review`, the dashboard applies, emails and uploads nothing anywhere.

**Interactive tools** (in the results section; the page still works without JavaScript):
- *Drop zone*: drag a CV onto the box; wrong file types and oversized files are refused
  before anything is sent.
- *Summary tiles*: click one (verified, sources disagree, blocked, closed) to filter.
- *Deadline radar*: the next 8 open deadlines, soonest first; click one to jump to the
  listing and open its reasoning.
- *Search* (press `/`), filter chips (verified?, can I apply?, closes within 14 days,
  include closed, include general international) and *Sort by* best match, deadline,
  most verified or title. "Showing X of Y" updates as you go.
- *My shortlist*: the ☆ on each result. Kept in this browser only, never sent anywhere.
- *Deadlines ahead*: a timeline with one dot per open listing (green verified, ochre
  partly verified, red sources disagree). Point at a dot for its name; click to open it.
- *Skill chips*: click a skill on a result to see every listing that names it.
- *Bookmarkable filters*: the current filters and sort are kept in the page address.
- *How verified*: click a level to show only those results.
- *Skill pills* in the profile form, with a live "N of M selected" count.

The script is served from the same address with a strict Content-Security-Policy (no
inline code, no eval). It never sends data and never inserts page text as HTML.
To check every interaction in a real browser (Node + Playwright):
`node scripts/ui_check.mjs http://127.0.0.1:8765 demo/cv/demo_cv.txt` (use a scratch
database: it uploads the demo CV).

## The review page

`/review` lists the Rwanda feed by default, with duplicates from other sources folded
under the primary official row. Each listing page shows: listing facts with evidence
quotes, the Rwanda relevance decision, verification checks, the cross-check table,
security findings, eligibility decisions, the score breakdown, generated documents with
their input/output hashes and citations, and the decision form with its log. The page
uses no JavaScript, a strict Content-Security-Policy, a per-process CSRF token, and
escapes all page text; non-http(s) links are shown as plain text.

## Your profile and eligibility

Copy `config/profile.example.toml` to `config/profile.toml` (gitignored) and fill in only
facts you are sure of. Eligibility has three honest outcomes: `blocked` (the listing
states a requirement you don't meet, quoted), `unclear` (a requirement exists but your
profile or the text isn't specific), and `no_blocker_found` (not a promise).

## Adding Greenhouse and Lever boards

Find the employer's board slug (`boards.greenhouse.io/<slug>` or `jobs.lever.co/<slug>`) and
add a `greenhouse` or `lever` source. Listings stay `uncertain` until you open the
employer's own careers page, confirm it links to that board, and set
`board_verified = true` with `board_verified_evidence = "<that page's URL>"`. Anyone can
open a job board under any company name, so this check matters.

## Daily runs and fresh data

`uv run backtoit daily` checks every enabled **real** source once (never the fictional
demo ones), with the same robots.txt, rate-limit and SSRF rules as any crawl. To run it
automatically every morning on Ubuntu:

```bash
uv run backtoit schedule            # shows the timer it would install; changes nothing
uv run backtoit schedule --install  # daily at 06:00 (or --at 07:30); runs at start-up if missed
uv run backtoit schedule --uninstall
```

The dashboard's **Data freshness** card shows when each source was last checked and its
health. A warning appears when real listings are more than 36 hours old. Listings
first found after your previous visit get a **New** badge and a "New since your last
visit" filter (a visit ends after 30 minutes without opening the dashboard).

## Demo listings are kept apart

Sources whose id starts with `demo-` are fictional (organisations named "Atlas Demo …").
They are **hidden by default** on the dashboard and review page; a bar says how many are
hidden, with a link to show them (`?demo=1`). `backtoit serve --demo` shows them by
default. A source on a fictional `atlas-demo-*` domain must use a `demo-` id, so a
fictional listing can never pass as real.

## Closed listings

A listing missing from 2 *healthy* runs of its source gets `closed_at` set. It is never
deleted, and it reopens if it comes back. Only a healthy run that found listings counts a
miss; every other run pauses closing.

## Source health

Every discovery run records one health verdict per source (table `source_health`,
append-only) and the `/review` page shows the latest one per source:

| State | Meaning | Closing |
| --- | --- | --- |
| healthy | responded and parsed within expected bounds | allowed (paused if 0 listings) |
| degraded | responded, but count, field coverage or item structure changed unusually | paused |
| parser_broken | unusable, empty without a "no openings" notice, or structurally incompatible | paused |
| blocked | robots.txt, login, HTTP 429 or a safety rule stopped the fetch | paused |
| failed | network or infrastructure failure | paused |

The verdict combines the listing count against the last healthy run with required-field
coverage (title and apply link), a fingerprint of the listing items' HTML structure (not
their words), and parser warnings; count alone never decides. A source can declare
`empty_state_marker = "There are no vacancies at the moment"` (or `allow_empty = true`) so
an empty page is healthy. Bump `ADAPTER_VERSIONS` in `pipeline/health.py` when an
adapter's parsing changes, so our own change is not read as a redesign. `seed-demo` run 4
shows every state with the fictional sources.

## Adding a Rwanda source

Add entries to `config/sources.toml` only after reading the site's robots.txt and terms
and checking by hand that the site really belongs to the organization. Authoritative
sources must record `organization_identity`, `rwanda_relevance_evidence` and
`last_manual_verification` (older than 365 days fails a verification check). Use
`allowed_paths` to limit what may be fetched and `cross_check_with` to name a second
official source for the same opportunities. Mark aggregators `role = "discovery_lead"`.

## Crawling real sources

Set `ATLAS_USER_AGENT` to something that identifies you. Then `uv run backtoit discover`.
The live client only contacts hosts in the registry (SSRF guard: no private, loopback,
link-local or metadata addresses, no IP literals, ports 80/443 only, checked on every
redirect hop and on robots.txt), obeys robots.txt (fails closed), waits at least
`min_interval_seconds` per host, retries at most 5 times, and stops on 401/403 rather
than trying to get around them.

## Docs

* [Architecture](docs/architecture.md)
* [Threat model](docs/threat-model.md)
* [Decision log](docs/decisions.md)
* [Configuration and environment variables](docs/configuration.md)

## Limitations

* Scam detection is rule-based and will miss well-crafted scams. Review is mandatory.
* Board ownership is verified by a human, once per board; there is no automatic check yet.
* Eligibility rules are English regexes; unusual phrasing comes out `no_blocker_found`.
* Only static HTML is parsed; JavaScript-rendered pages return no listings. Playwright is
  not used yet, so its safety limits are designed (see threat model) but not built.
* Verification compares stored listings from registered official sources; it does not
  yet fetch a separate official confirmation page per listing.
* Rwanda relevance uses English keyword rules; Kinyarwanda and French listings may fall
  to "General international" and need a human look.
* Scanned PDFs (no text layer) are not OCR'd; their deadline must be read by a person.
* Eligibility rules read the listing text, not yet the eligibility section of a linked PDF.
* The CV reader is pattern-based; unusual CV layouts need corrections on the confirm form.
* SQLite only; the Postgres/Supabase repository is not written yet.
