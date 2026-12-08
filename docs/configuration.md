# Configuration

All configuration comes from environment variables. Copy `.env.example` to `.env` for
local use; `.env` is gitignored. Secrets are never logged.

| Variable | Default | Purpose |
|---|---|---|
| `ATLAS_DATABASE_PATH` | `var/atlas.db` | SQLite file. |
| `ATLAS_SOURCES_FILE` | `config/sources.toml` | Curated source registry. |
| `ATLAS_PROFILE_FILE` | `config/profile.toml` | Your candidate profile (gitignored, written with owner-only permissions by the /profile page). Missing = eligibility skipped. |
| `ATLAS_USER_AGENT` | `OpportunityAtlasBot/0.1 (...)` | Sent on every request; set a real contact URL before crawling live sources. |
| `ATLAS_HTTP_TIMEOUT_SECONDS` | `15` | Per-request timeout. |
| `ATLAS_HTTP_MAX_ATTEMPTS` | `3` | Retries for 429/5xx/transport errors, clamped to 1–5. |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Model for judgment steps (milestone 5+). |
| `ANTHROPIC_API_KEY` | unset | Secret. Only needed from milestone 5. Never put it in source, prompts, or logs. |

## Source registry fields (`config/sources.toml`)

| Field | Required | Purpose |
|---|---|---|
| `role` | no (`authoritative`) | `authoritative` or `discovery_lead` |
| `official_domains` | yes | Domains this source may send applicants to |
| `organization_identity` | authoritative | Who runs the source, as checked by a human |
| `country` | no | ISO code; `RW` lets a listing with no location count as Rwanda-based |
| `rwanda_relevance_evidence` | authoritative | Why this source matters for Rwanda |
| `allowed_paths` | no | URL path prefixes that may be fetched |
| `min_interval_seconds` | no | Crawl politeness per host (robots.txt `Crawl-delay` also honoured) |
| `last_manual_verification` | authoritative | Date a human last confirmed the source is genuine |
| `cross_check_with` | no | Other source ids that publish the same opportunities |

## Commands

| Command | Network |
|---|---|
| `atlas seed-demo [--runs config/demo_runs.toml]` | none |
| `atlas discover [--offline] [--source ID]` | live unless `--offline` |
| `atlas list [--include-international] [--status S] [--open-only] [--hide-blocked]` | none |
| `atlas review ID approve|reject|mark_uncertain --actor NAME [--note]` | none |
| `atlas serve [--port 8765]` | listens on 127.0.0.1 only unless `--allow-remote` |
