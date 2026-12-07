# Decision log

Newest last. Each entry: context, decision, consequences.

**D-001 (2026-12-07) Fresh repository.** No existing Opportunity Atlas code was found in
the workspace or the GitHub repositories visible to this session, so the project was
scaffolded from scratch with `uv init --lib`. *Consequence:* nothing was rewritten.

**D-002 Default model `claude-opus-5-5`, override with `CLAUDE_MODEL`.** The brief named
`claude-opus-5`; the current Opus model ID available at build time is `claude-opus-5-5`.
Using a non-existent ID would fail every call, so the default follows the live ID and
the env var keeps it overridable. No LLM code exists yet.

**D-003 Deterministic before generative.** Fetching, parsing, deadline normalization,
dedup and the scam policy are plain code with tests. The LLM is reserved for extraction
of unstructured pages (milestone 5) and judgment calls, with typed JSON output.

**D-004 SQLite now, Postgres behind the same protocol later.** `Repository` is a
`typing.Protocol`; migrations are portable SQL with `.up.sql`/`.down.sql`. This keeps
tests hermetic and fast. Alembic was not adopted yet to avoid a second schema source of truth.

**D-005 Evidence is structurally enforced.** `Evidence` must carry a quote or selector
or be explicitly `missing`; a `Claim` with a value cannot have missing evidence. This
makes rule 3 a type error rather than a convention.

**D-006 Conservative statuses.** REJECT > EXPIRED > UNCERTAIN > NEEDS_REVIEW; nothing
reaches APPROVED without `record_review`. Missing or ambiguous deadlines are UNCERTAIN.

**D-007 Fail closed on robots.txt errors.** Network errors and 401/403 for robots.txt
mean "disallowed"; 404 means "no rules" per RFC 9309.

**D-008 Manual redirect handling.** httpx `follow_redirects=False`; each hop is
canonicalized and checked so scheme downgrades and cross-domain hops are visible to policy.

**D-009 Offline demo by default.** The shipped registry uses `example.edu`/`example.org`
domains and `atlas discover --offline` reads saved fixtures, so a fresh checkout never
crawls a real site by accident.

**D-010 (2026-12-07) Reach and fit before model extraction.** Greenhouse and Lever publish
public JSON for job boards, covering many employers with no HTML scraping and no model
calls. They and the profile filters ship before brief step 5.

**D-011 ATS boards are untrusted until a human ties them to the employer.** Anyone can
create a board under any name. `board_verified` needs `board_verified_evidence`; without
it every listing carries `ats_board_unverified` (WARN) and stays `uncertain`.

**D-012 Eligibility says "no blocker found", never "eligible".** Hard filters only
detect stated requirements. Absence of a match is not proof of eligibility, and a profile
field left blank makes rules answer `unclear`.

**D-013 Close, don't delete.** Two consecutive successful misses set `closed_at`.
Empty or failed runs never close anything, because a changed page layout would otherwise
close every listing at once.
