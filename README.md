# Opportunity Atlas

Finds internships and scholarships from a short list of curated public sources, keeps
evidence for every claim, flags scams and uncertainty, and leaves every decision to a
human. It never applies, emails, or contacts anyone.

**Status: milestone 1–4 slice plus parts of 6–7.** Discovery → policy → persistence →
human review works end to end from saved fixtures. LLM extraction, authoritative-page
verification, matching, drafting, digest, API and scheduling are not built yet. See
[docs/architecture.md](docs/architecture.md).

## Quick start (Ubuntu 24.04)

```bash
# 1. Install uv (https://docs.astral.sh/uv/) if you don't have it
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Install Python 3.12 and dependencies
uv sync

# 3. Run the offline demo: no network, saved fixtures only
uv run atlas migrate up
uv run atlas discover --offline
uv run atlas list
uv run atlas list --status needs_review

# 4. Record a human decision (the only way a listing becomes "approved")
uv run atlas review <opportunity-id> approve --actor you --note "checked the official page"

# 5. Run every quality gate
./scripts/check.sh
```

Running `atlas discover --offline` twice gives the same 10 listings: re-runs update,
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
* Organization ownership of ATS-hosted listings is not verified yet.
* Only static HTML is parsed; JavaScript-rendered pages return no listings.
* SQLite only; the Postgres/Supabase repository is not written yet.
