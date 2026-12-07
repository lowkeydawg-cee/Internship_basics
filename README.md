# Opportunity Atlas

Finds internships and scholarships from a short list of curated public sources, keeps
evidence for every claim, flags scams and uncertainty, and leaves every decision to a
human. It never applies, emails, or contacts anyone.

**Status: milestones 1–4, parts of 6–7, and roadmap Phase 1.** Discovery from RSS, HTML,
Greenhouse and Lever → scam policy → eligibility filters against your profile →
persistence with closed-listing detection → human review works end to end from saved
fixtures. Model-based extraction, official-page verification, scoring, drafting, digest,
API and scheduling are not built yet. See [docs/architecture.md](docs/architecture.md).

## Quick start (Ubuntu 24.04)

```bash
# 1. Install uv (https://docs.astral.sh/uv/) if you don't have it
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Install Python 3.12 and dependencies
uv sync

# 3. Run the offline demo: no network, saved fixtures, a fictional profile
export ATLAS_PROFILE_FILE=tests/fixtures/profile_demo.toml
uv run atlas migrate up
uv run atlas discover --offline
uv run atlas list
uv run atlas list --status needs_review --open-only --hide-blocked

# 4. Record a human decision (the only way a listing becomes "approved")
uv run atlas review <opportunity-id> approve --actor you --note "checked the official page"

# 5. Run every quality gate
./scripts/check.sh
```

Running `atlas discover --offline` twice gives the same 17 listings: re-runs update,
they never duplicate.

## What the demo shows

| Listing (fixture) | Result | Why |
|---|---|---|
| Climate Data research internship | `needs_review` | Official domain, dated deadline, evidence for each field |
| Same listing via `?utm_source=` link | merged | Same canonical URL fingerprint |
| First-Gen Scholarship 2026 | `expired` | Deadline 1 March 2026 has passed |
| "Guaranteed" scholarship | `rejected` | Asks for a fee paid by gift card, urgency pressure |
| Engineering Bursary | `uncertain` | `03/04/2027` is ambiguous (March 4 or April 3) |
| Data Science Fellowship | `uncertain` | Hidden text tries to instruct an AI |
| Community Leadership Award | `uncertain` | No apply link |
| Robotics Software Intern | `needs_review` | Official domain |
| Hardware Test Intern | `uncertain` | Greenhouse ATS link (allowed), no deadline |
| Remote Data Entry Intern | `rejected` | Asks for SSN and bank details, WhatsApp, lookalike domain |
| Mechanical Design Intern | `rejected` | `acme-robotlcs` lookalike domain |

Job-board listings (fictional Greenhouse and Lever boards, demo profile):

| Listing | Policy | Eligibility | Why |
|---|---|---|---|
| Software Engineering Intern (Summer 2027) | `uncertain` | no blocker found | Board not yet verified as the employer's |
| Data Science Intern | `uncertain` | blocked | "unable to provide visa sponsorship", US work authorization |
| Hardware Intern - Defense Programs | `uncertain` | blocked | "Must be a U.S. citizen" |
| Research Intern, Perception (PhD) | `uncertain` | blocked | "PhD students only" |
| Product Design Intern | `uncertain` | no blocker found | Open to Rwanda, Kenya and Uganda |
| Software Engineering Intern (Lever) | `uncertain` | blocked | Canada work authorization |
| Marketing Intern | `rejected` | n/a | Fee via Cash App |
| Senior Staff Engineer | not stored | n/a | Not an internship title |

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

## Closed listings

A listing missing from 2 consecutive successful runs of its source gets `closed_at` set.
It is never deleted, and it reopens if it comes back. Runs that fail or parse nothing
never close anything.

## Crawling real sources

Add entries to `config/sources.toml` only after reading the site's robots.txt and terms.
Set `ATLAS_USER_AGENT` to something that identifies you. Then `uv run atlas discover`.
The client obeys robots.txt (fails closed), waits at least `min_interval_seconds` per host,
retries at most 5 times, and stops on 401/403 rather than trying to get around them.

## Docs

* [Architecture](docs/architecture.md)
* [Threat model](docs/threat-model.md)
* [Decision log](docs/decisions.md)
* [Configuration and environment variables](docs/configuration.md)

## Limitations

* Scam detection is rule-based and will miss well-crafted scams. Review is mandatory.
* Board ownership is verified by a human, once per board; there is no automatic check yet.
* Eligibility rules are English regexes; unusual phrasing comes out `no_blocker_found`.
* Only static HTML is parsed; JavaScript-rendered pages return no listings.
* SQLite only; the Postgres/Supabase repository is not written yet.
