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

**D-014 (2026-12-07) Rwanda-first scope.** The default product is Rwanda-related
opportunities, not a global scraper. Every listing gets exactly one of four relevance
categories with the rule and quote behind it; the default feed is the first three.
"Open to all nationalities" counts as general international, because counting it would
let the default feed fill with global listings.

**D-015 Leads are not sources.** Aggregators, search results, social posts and
third-party boards are `discovery_lead` sources. Their rows are kept for discovery and
linked to the matching official row, but they are never verified and never the place to
apply.

**D-016 Disagreement stops confident recommendations.** When two official sources state
different deadlines, fees, funding, eligibility, visa/work terms or apply links, the
listing becomes `uncertain` with `cross_check_required`, its recommendation is capped at
"needs review", and approval needs an explicit acknowledgement.

**D-017 Fingerprints are per source.** A lead and an official page describing the same
listing stay separate rows linked by the cross-check, so a lead can never overwrite the
official record.

**D-018 Public Suffix List offline.** `tldextract` with its bundled snapshot, private
suffixes included, and no network refresh. Without the PSL every `*.gov.rw` and
`*.ac.rw` site looked like one organization.

**D-019 The review page is a local tool.** FastAPI + Jinja2 with no JavaScript, strict
CSP, CSRF token, bound to 127.0.0.1. It can only write review decisions; it has no code
path to apply, email, message, upload or post.

**D-020 Checklists before drafts.** The first generated document is a deterministic
"what to prepare" checklist built only from quoted listing text and the profile, with
input/output hashes, generator version and citations. Model-written drafts come later
and will use the same provenance record.

**D-021 (2026-12-07) First real sources: HEC, UR Mastercard Scholars, National Internship
Programme.** Picked by Saint from the shortlist. Page snapshots were fetched once from
Saint's laptop (robots.txt first, 10 s apart) and committed as fixtures, so tests and the
demo never hit these sites. A source can carry `relevance_hint` (with
`rwanda_relevance_evidence`) for pages that state no location, e.g. HEC scholarships are for
Rwandan citizens and usually abroad; study loans override it as Rwanda-based.

**D-022 Our own robots.txt matcher.** Python's `urllib.robotparser` ignores `*` and `$`
wildcards, so rules such as HEC's `Disallow: /*?id=*` were silently not applied.
`RobotsRules` implements RFC 9309 matching (longest match, Allow wins ties, merged groups).

**D-023 (2026-12-08) Deadlines read from official documents, deterministically.** HEC
puts each deadline inside a linked PDF. After a crawl, a listing with no deadline whose
link is a PDF on its own source's official domain and allowed paths is fetched through
the same guarded fetcher and its text read (pypdf, page and size caps, encrypted PDFs
refused). A date counts only on a line that says "deadline", "closing date", "on or
before" and similar, or directly under such a heading. The PDF URL and the quoted line
become the deadline's evidence. Several different dates are all kept, the earliest is
used, and the record stays uncertain. No language model is used: a regex with a quote is
auditable, free, and works offline. LLM extraction can be added later behind the same
evidence contract.

**D-024 (2026-12-08) The CV is read on your machine and only suggests.** `/profile` reads
an uploaded PDF, Word or text CV in memory (2 MB cap, never written to disk or logged,
never sent anywhere) and suggests citizenship, degree, field, graduation year and skills,
each with the CV line it came from. Nothing is saved until you tick a suggestion or type a
value and press Save. Work authorization and sponsorship are never suggested, because CVs
rarely state them reliably. The profile file is written atomically with owner-only
permissions, and saving recomputes eligibility and scores for every listing.

**D-025 (2026-12-08) Verification level is a summary, not a new judgement.** `/results`
labels each listing high, medium or low from the existing verification result: high
when the listing's verification state is "verified"; low when there is no verification,
the sources disagree (cross_check_required), or a key check failed (authoritative source,
no security findings, official apply link); medium otherwise. The passed/total checks
stay visible beside the label.
