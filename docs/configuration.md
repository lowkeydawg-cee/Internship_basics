# Configuration

All configuration comes from environment variables. Copy `.env.example` to `.env` for
local use; `.env` is gitignored. Secrets are never logged.

| Variable | Default | Purpose |
|---|---|---|
| `ATLAS_DATABASE_PATH` | `var/atlas.db` | SQLite file. |
| `ATLAS_SOURCES_FILE` | `config/sources.toml` | Curated source registry. |
| `ATLAS_PROFILE_FILE` | `config/profile.toml` | Your candidate profile (gitignored). Missing = eligibility skipped. |
| `ATLAS_USER_AGENT` | `OpportunityAtlasBot/0.1 (...)` | Sent on every request; set a real contact URL before crawling live sources. |
| `ATLAS_HTTP_TIMEOUT_SECONDS` | `15` | Per-request timeout. |
| `ATLAS_HTTP_MAX_ATTEMPTS` | `3` | Retries for 429/5xx/transport errors, clamped to 1–5. |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Model for judgment steps (milestone 5+). |
| `ANTHROPIC_API_KEY` | unset | Secret. Only needed from milestone 5. Never put it in source, prompts, or logs. |
