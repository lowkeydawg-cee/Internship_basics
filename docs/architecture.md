# Architecture

Opportunity Atlas is a pipeline of small, deterministic stages with one human gate.
LLM calls (later milestones) are confined to judgment-heavy steps and always return
typed JSON that is validated before use.

```
config/sources.toml ──► Source registry (curated, official_domains per source)
                              │
                              ▼
                 PoliteHttpClient  ── robots.txt, per-host rate limit, bounded retries,
                              │        redirect audit, 401/403 = stop (never bypass)
                              ▼
            Adapter (RSS/Atom via defusedxml │ static HTML via BeautifulSoup)
                              │   every field = Claim(value, Evidence(url, quote|selector|missing))
                              ▼
         Normalize: deadline (ambiguity -> uncertainty) · canonical URL · fingerprint
                              ▼
         Policy: fee / credential / lookalike domain / redirect / urgency / injection
                              │   REJECT > EXPIRED > UNCERTAIN > NEEDS_REVIEW
                              ▼
         Rwanda relevance (one of 4 categories, rule + quote) · eligibility
                              ▼
         Repository (idempotent upsert by per-source fingerprint; crawl_runs audit)
                              ▼
         Derive, after all sources: expiry · cross-check between official sources ·
         verification checks · explainable score · checklist document with provenance
                              ▼
         Offline review page /review  or  `atlas review` ── the only path to APPROVED
         (approval = ready for manual action; snapshot + SHA-256 logged)
```

The live fetcher runs behind `SsrfGuard` (registry allowlist, public IPs only) and the
path allowlist. `atlas seed-demo` replays saved fixtures with no network.

Eligibility runs after policy when a profile is configured and is stored per listing.
Closed-listing detection runs at the end of each successful, non-empty crawl.

Later stages, not built yet: evidence-first LLM extraction (5), fetching a separate
official confirmation page per listing (rest of 6), CV and cover-note drafts (9),
digest (10), scheduling/compose (11).

## Module map

| Module | Responsibility |
|---|---|
| `domain/models.py` | Pydantic models. `Evidence` must point at content or be `missing=True`; a `Claim` with a value cannot cite missing evidence. |
| `sources.py` | Loads the TOML registry; refuses a source off its own `official_domains` or `allowed_paths`, and (strict mode) an authoritative source without identity, Rwanda evidence and verification date. |
| `net/urls.py` | Canonical URL form (drops tracking params, fragments, default ports); refuses non-http(s) and embedded credentials. |
| `net/policy.py` | `RobotsPolicy` (RFC 9309 semantics, cached per origin; errors = disallow) and `RateLimiter` (injectable clock). |
| `net/http.py` | `PoliteHttpClient`: manual redirect following with audit, max 5 redirects, max 5 attempts, 2 MB body cap. Transport injectable. |
| `adapters/` | Deterministic parsers. Page text is data; `<script>`, `<style>`, zero-width and bidi characters are stripped. |
| `adapters/ats.py` | Greenhouse and Lever board JSON; keeps internship titles only (configurable `title_pattern`). |
| `domain/profile.py` | Versioned candidate profile; every field supplied by the candidate, blanks allowed. |
| `matching/eligibility.py` | Hard filters (sponsorship, work authorization, citizenship, country, graduation, degree, location, kind) with quoted evidence. |
| `normalize/` | `normalize_deadline` never guesses a year or a day/month order. `fingerprint` prefers canonical apply URL. |
| `policy/scam.py` | Rule-based signals with quoted evidence. |
| `storage/` | Reversible SQL migrations (portable to Postgres) and `SQLiteRepository` implementing the `Repository` protocol. |
| `pipeline/discover.py` | One crawl run per source; failures recorded on the run row, never crash the batch. |
| `net/ssrf.py` | `SsrfGuard`: scheme, port, IP-literal, allowlist and resolved-IP checks before every request. |
| `matching/rwanda.py` | Rwanda relevance classifier: exactly one category per listing, with rule, field and quote. |
| `matching/crosscheck.py` | Compares deadline, eligibility, funding, fee, visa/work and apply URL between official sources; links leads to official rows. |
| `matching/verification.py` | Named pass/fail checks: authoritative source, identity, manual verification age, official apply domain, HTTPS, security findings, evidence, cross-check. |
| `matching/score.py` | Points per component with reasons; caps the recommendation when uncertain. |
| `documents/checklist.py` | Deterministic preparation checklist with citations and hashes. |
| `pipeline/derive.py` | Runs expiry, cross-check, verification, score and documents after every crawl. |
| `security/untrusted.py` | Nonce-fenced wrapping of page text for any future model call. |
| `web/` | FastAPI + Jinja2 review page. |
| `observability.py` | structlog JSON with key- and value-based secret redaction. |

## Idempotency

* `opportunities.fingerprint` is UNIQUE. A re-run updates `last_seen_run_id` and content
  but never creates a duplicate row. Tracking-parameter variants share a fingerprint.
* A human `approved` status survives re-crawls; a new policy REJECT still overrides it.
* Notifications (milestone 10) will key on `(opportunity_id, digest_date)` for the same reason.

## Persistence

SQLite is used locally and in tests. The migration SQL avoids dialect features so the
same files run on PostgreSQL/Supabase; a `PostgresRepository` implementing the same
protocol is a later step (decision D-004).
