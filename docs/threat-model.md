# Threat model

Scope: discovery (fetch, parse, normalize, policy, persist), Rwanda relevance,
cross-check, verification, scoring, documents, and the offline review page.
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
| T20 | SSRF: a source or redirect points the crawler at internal services or cloud metadata | `SsrfGuard` on every hop and on robots.txt: http(s) only, ports 80/443, no IP literals, no `localhost`/`.local`/`.internal`, host must be on the registry allowlist, every resolved IP must be public | `test_security_net.py::test_ssrf_*`, `test_redirect_to_internal_address_is_blocked_before_request` |
| T21 | Path escape inside an allowed domain (`/opportunities/../admin`, `%2e%2e`) | `path_allowed` decodes and normalizes dot segments, refuses backslashes; checked on the final URL after redirects | `test_path_allowlist*` |
| T22 | Lookalike of another registered organization (`minict-gov-rw.example.net`) | Lookalike check runs against every official domain in the registry, not only the source's own | `test_malicious_aggregator_items` |
| T23 | Aggregator or search result treated as the official source | `role = "discovery_lead"`: WARN `discovery_lead_only`, never verified, page links to the official row | `test_lead_is_never_verified_and_points_to_official` |
| T24 | Official sources contradict each other | Cross-check on deadline, eligibility, funding, fee, visa/work authorization and apply URL; disagreement sets `cross_check_required`, status UNCERTAIN, recommendation capped at "needs review", approval needs an explicit acknowledgement | `test_contradictory_official_sources_require_cross_check`, `test_uncertain_approval_needs_acknowledgement` |
| T25 | Prompt injection reaching a future model call | `wrap_untrusted` fences page text with a random nonce the text cannot close and flags instruction-like text | `test_untrusted_text_cannot_close_its_fence` |
| T26 | Stored XSS through listing text, `javascript:` apply links, clickjacking, CSRF on the review page | Jinja2 autoescape, no JavaScript, CSP `default-src 'none'`, `X-Frame-Options: DENY`, CSRF token, non-http(s) links rendered as text, localhost bind unless `--allow-remote` | `test_review_web.py` |
| T27 | Approval later disputed or record changed after approval | Each decision stores the full snapshot the human saw and its SHA-256 | `test_approval_logs_snapshot_hash` |
| T28 | Crawling paths a site forbids with wildcard robots rules | `RobotsRules` (RFC 9309 wildcards and `$`), replacing the standard-library parser that ignored them | `test_net_policy.py::test_robots_*`, `test_real_sources.py::test_robots_files_allow_our_paths` |
| T29 | Secrets inside saved page snapshots | Live tokens (e.g. a CSRF token in the LMIS page) are replaced with `REDACTED` before committing | `test_snapshots_carry_no_live_tokens` |
| T30 | Hostile PDF or Word file (zip bomb, XML entities, encrypted, malformed, huge) | `adapters/pdf_text` and `cv/extract`: content sniffing, size and page caps, unpacked XML cap, defusedxml, encrypted PDFs refused, every parser error becomes a refusal | `test_document_deadlines.py::test_broken_or_fake_documents_never_crash`, `test_cv_dashboard.py::test_docx_*_bomb_is_refused` |
| T31 | A linked "official" PDF that redirects off-site or outside allowed paths | Linked documents are fetched only over HTTPS on the source's official domain and allowed paths, through the SSRF-guarded fetcher | `test_links_off_the_official_paths_are_never_fetched` |
| T32 | CV personal data leaking | CV never sent anywhere; emails, phones and ID numbers removed before it is stored in the local DB; "Delete my CV"; CSRF token; page binds to 127.0.0.1 | `test_cv_dashboard.py` |
| T33 | Text in a CV or PDF trying to steer the tool ("ignore previous instructions") | Readers are patterns, not a model; injected text is reported and holds the listing for review; every CV fact needs confirmation | `test_prompt_injection_in_cv_is_reported_and_has_no_effect`, `test_prompt_injection_in_pdf_is_data_and_holds_the_listing` |
| T34 | A site redesign, outage or block silently closing real listings | Source health verdict per run; only healthy runs with listings may close; blocked/failed/broken/degraded pause closing; history kept | `test_source_health.py::test_redesign_fixture_closes_nothing` and the state tests |
| T35 | Page text steering the health verdict | Verdict built only from counts, hashes and our own fixed wording; page text never enters reasons or warnings; error details have query strings and secrets removed | `test_page_text_never_reaches_reason_or_warnings`, `test_error_detail_is_redacted_and_bounded` |

## Residual risks (honest list)
* Regex policy has false negatives: a well-written scam with no fee language on an
  official-looking domain will reach NEEDS_REVIEW. Human review remains mandatory.
* DNS rebinding: the SSRF guard resolves a host and checks the addresses, but httpx
  resolves again when it connects. A hostile DNS server with a very short TTL could
  answer differently the second time. Fix before any hosted deployment: pin the checked
  IP in a custom transport, or run the crawler in a network namespace with no route to
  private ranges.
* Playwright is not used. When it is added it must run with: the same SSRF guard on every
  request via route interception, no downloads, no permissions, JavaScript dialogs
  dismissed, a page timeout, a request count cap, a fresh context per page, and no
  stored cookies or logins.
* The Public Suffix List is the snapshot bundled with `tldextract`; it is not refreshed
  automatically (an online refresh would be an unaudited network call).
* Registry `last_manual_verification` dates are only as honest as the person who sets them.
* ATS board ownership is a one-time human check; it is not re-verified automatically.
* Eligibility regexes miss unusual phrasing and non-English listings.
* A compromised curated source would be trusted for organization name.
* No authenticated Postgres deployment exists yet, so DB access control is untested.
* The CV and PDF readers are English regexes. Scanned (image-only) PDFs give no text; there is no OCR.
