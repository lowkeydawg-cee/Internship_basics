# Threat model

Scope: the discovery slice (fetch, parse, normalize, policy, persist, human review).
Method: assets, trust boundaries, threats (STRIDE-ish), mitigations, and residual risk.

## Assets
* The candidate's trust: never present a scam or fabricated fact as a real opportunity.
* Candidate profile data (later milestones): PII, never sent to sources.
* Secrets: `ANTHROPIC_API_KEY`, database credentials.
* Integrity of the review record: who approved what, when.

## Trust boundaries
1. **Internet → fetcher.** All page content is untrusted, including feeds from curated sources.
2. **Parsed text → LLM (later).** Page text crosses as quoted data, never as instructions.
3. **System → human.** Only a human action produces `approved`.
4. **System → outside world.** No outbound actions exist in code: no email, no form submission, no posting.

## Threats and mitigations

| # | Threat | Mitigation in this slice | Test |
|---|---|---|---|
| T1 | Fee scam ("pay a processing fee", gift cards, wire transfer) | `fee_request` REJECT with quoted evidence; negation-aware so "no application fee" passes | `test_policy.py::test_fee_*` |
| T2 | Credential harvesting (SSN, bank details, passwords) | `credential_harvest` REJECT | `test_credential_harvest_rejects` |
| T3 | Fake / lookalike apply domains (`acme-careers.net`, `acrne.com`, punycode) | `classify_domain`: official domains, homoglyph skeletons, edit distance, brand+word, punycode; known ATS hosts allowed as INFO | `test_classify_domain`, `test_subdomain_brand_lookalikes` |
| T4 | Suspicious redirects | Redirects followed manually, each canonicalized; unsafe schemes refused; cross-domain redirect = WARN | `test_http.py::test_*redirect*` |
| T5 | Prompt injection in page text (incl. hidden `display:none`) | Deterministic parsers never interpret text; `prompt_injection` WARN keeps the record UNCERTAIN; later LLM prompts will wrap text as quoted data | `test_prompt_injection_flagged`, pipeline fixture |
| T6 | Urgency pressure / off-channel contact | WARN → UNCERTAIN | `test_urgency_and_off_channel_warn` |
| T7 | Hostile XML (XXE, billion laughs) | `defusedxml` | `test_rss_xxe_refused` |
| T8 | Trojan-source / invisible characters | Zero-width and bidi controls stripped; bandit B613 in CI | `test_bidi_controls_stripped` |
| T9 | Bypassing access controls | 401/402/403/407/451 raise `AccessControlledError`; robots errors = disallow; no CAPTCHA/login code exists | `test_login_or_forbidden_is_not_bypassed`, robots tests |
| T10 | Over-crawling | Per-host min interval (≥1 s, default 10 s), honours `Crawl-delay`, bounded retries honouring `Retry-After` (capped 300 s) | `test_rate_limiter_waits_per_host`, `test_retries_are_bounded` |
| T11 | Fabricated facts | `Claim`/`Evidence` validators make unsupported values unrepresentable; missing fields stay `None` + `missing=True` | `test_models.py` |
| T12 | Uncertainty laundered into confidence | Ambiguous/missing deadline or missing URL forces UNCERTAIN; nothing auto-approves | `test_deadline_uncertain`, `test_rss_end_to_end` |
| T13 | Secret leakage | Settings `repr=False` for key; log processor redacts secret-named keys and `sk-ant-…`/`Bearer` values; `.env` gitignored | `test_config_logging.py` |
| T14 | Approving a scam by mistake | Repository refuses `approve` on a policy-REJECTED row | `test_cannot_approve_policy_rejected` |
| T15 | Duplicate notifications on retry | Fingerprint uniqueness now; notification idempotency key in milestone 10 | `test_rerun_is_idempotent` |

| T16 | Fake job board using a real company's name | `ats_board_unverified` WARN until a human records the employer page that links to the board | `test_unverified_board_holds_listings_uncertain`, `test_verified_flag_requires_evidence` |
| T17 | Candidate profile leaking | `config/profile.toml` gitignored; profile never sent to sources; only a fictional profile is committed | `.gitignore`, `tests/fixtures/profile_demo.toml` |
| T18 | Layout change closes every listing | Closing skipped when a run parses 0 listings or fails | `test_empty_page_never_closes_everything`, `test_failed_run_never_closes` |
| T19 | Hostile ATS payloads (HTML instead of JSON, wrong shapes, double-encoded HTML) | Shape checks, `BoardParseError` fails the run cleanly, entity decoding capped at 3 passes, 2000-posting cap | `test_ats.py` |

## Residual risks (honest list)
* Regex policy has false negatives: a well-written scam with no fee language on an
  official-looking domain will reach NEEDS_REVIEW. Human review remains mandatory.
* `registrable_domain` is a heuristic, not the Public Suffix List.
* ATS board ownership is a one-time human check; it is not re-verified automatically.
* Eligibility regexes miss unusual phrasing and non-English listings.
* A compromised curated source would be trusted for organization name.
* No authenticated Postgres deployment exists yet, so DB access control is untested.
