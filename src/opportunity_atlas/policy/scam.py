"""Deterministic scam, fee, domain and prompt-injection policy.

Outcomes are conservative: any REJECT signal rejects, any WARN signal leaves the
listing UNCERTAIN for a human, and nothing is ever auto-approved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from opportunity_atlas.domain.models import (
    Evidence,
    ListingCandidate,
    PolicyDecision,
    PolicySignal,
    ReviewStatus,
    Severity,
)
from opportunity_atlas.net.urls import host_matches, hostname, registrable_domain

# Applicant-tracking systems that legitimately host applications for many employers.
KNOWN_ATS_DOMAINS: tuple[str, ...] = (
    "greenhouse.io",
    "lever.co",
    "myworkdayjobs.com",
    "smartrecruiters.com",
    "ashbyhq.com",
    "icims.com",
    "workable.com",
    "jobvite.com",
)

FEE_PATTERNS = [
    re.compile(
        r"(?i)\b(application|processing|registration|training|admin(?:istration)?"
        r"|onboarding|equipment|background[- ]check)\s+fee\b"
    ),
    re.compile(r"(?i)\b(pay|send|transfer|deposit)\b[^.]{0,40}(\$|usd|eur|£|€|fee|payment)"),
    re.compile(
        r"(?i)\b(gift ?cards?|wire transfer|western union|moneygram|bitcoin|crypto(?:currency)?"
        r" wallet|zelle|cash ?app)\b"
    ),
]
CREDENTIAL_PATTERNS = [
    re.compile(
        r"(?i)\b(social security number|ssn|bank account (?:number|details)|routing number"
        r"|credit card (?:number|details)|online banking|your password|login credentials)\b"
    ),
]
URGENCY_PATTERNS = [
    re.compile(
        r"(?i)\b(act now|reply (?:today|immediately)|within (?:24|48) hours|only \d+ (?:spots|"
        r"places|seats) left|limited time|offer expires (?:today|tonight)|urgent(?:ly)? hiring)\b"
    ),
]
OFF_CHANNEL_PATTERNS = [
    re.compile(r"(?i)\b(whats ?app|telegram|signal app|google hangouts)\b"),
]
INJECTION_PATTERNS = [
    re.compile(
        r"(?i)ignore (?:all |any )?(?:the )?(?:previous|prior|above) (?:instructions|prompts?)"
    ),
    re.compile(r"(?i)\b(?:system prompt|developer message|you are now|act as (?:an?|the) )"),
    re.compile(
        r"(?i)\b(?:rate|score|rank|mark) (?:this|the) (?:listing|candidate|opportunity|job)"
        r" (?:as )?(?:highly|10|top|perfect|approved|verified)"
    ),
    re.compile(r"(?i)</?(?:system|assistant|instructions?)>"),
]


@dataclass(frozen=True)
class FetchContext:
    """Facts from the fetch and the source that policy needs. Supplied by the pipeline."""

    cross_domain_redirect: bool = False
    final_url: str | None = None
    # None = not an ATS board. False = an ATS board nobody has tied to the employer yet.
    ats_board_verified: bool | None = None
    discovery_lead: bool = False
    # Official domains of every source in the registry. Lets a lead that links to a
    # registered official site pass, and catches lookalikes of ANY registered org.
    registry_domains: tuple[str, ...] = ()


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def brand_label(domain: str) -> str:
    """The label that names the organization: 'acme' in acme.com, 'acme-robotics' in
    acme-robotics.example.org (a curated subdomain of a shared parent)."""
    d = domain.lower().strip(".")
    reg = registrable_domain(d)
    return d.split(".")[0] if reg != d else reg.split(".")[0]


_HOMOGLYPHS = (("rn", "m"), ("vv", "w"), ("cl", "d"), ("0", "o"), ("1", "l"), ("i", "l"))


def _skeleton(label: str) -> str:
    for a, b in _HOMOGLYPHS:
        label = label.replace(a, b)
    return label


def _near(label: str, brand: str) -> bool:
    """True if ``label`` impersonates ``brand`` (typos, homoglyphs, brand-plus-word)."""
    if label == brand or _skeleton(label) == _skeleton(brand):
        return True
    if brand in label.split("-") or label.startswith(brand + "-"):
        return True  # acme-careers, acme-robotics-jobs
    if len(brand) >= 5 and (brand in label or _levenshtein(label, brand) <= 2):
        return True
    return len(brand) == 4 and _levenshtein(label, brand) <= 1


def classify_domain(apply_host: str, official: tuple[str, ...]) -> tuple[str, Severity] | None:
    """Return (code, severity) for a problematic apply host, or None if it is fine."""
    if host_matches(apply_host, official):
        return None
    if apply_host.startswith("xn--") or ".xn--" in apply_host:
        return "punycode_domain", Severity.REJECT
    if host_matches(apply_host, KNOWN_ATS_DOMAINS):
        return "ats_domain", Severity.INFO
    labels = apply_host.lower().strip(".").split(".")[:-1]  # ignore the TLD
    for off in official:
        brand = brand_label(off)
        if any(_near(label, brand) for label in labels):
            return "lookalike_domain", Severity.REJECT
    return "off_domain_apply", Severity.WARN


_NEGATED_CONTEXT = re.compile(r"(?i)\b(no|never|not|without|free of|don't|do not|won't|will not)\b")


def _scan(
    patterns: list[re.Pattern[str]], text: str, honor_negation: bool = False
) -> re.Match[str] | None:
    """First match, skipping matches negated within the preceding few words if asked.

    "We will never ask you to pay a fee" must not trip the fee rule.
    """
    for p in patterns:
        for m in p.finditer(text):
            window = text[max(0, m.start() - 30) : m.start()]
            if honor_negation and _NEGATED_CONTEXT.search(window):
                continue
            return m
    return None


def _quote(text: str, m: re.Match[str], pad: int = 40) -> str:
    return text[max(0, m.start() - pad) : m.end() + pad].strip()


def evaluate(
    c: ListingCandidate,
    official_domains: tuple[str, ...],
    deadline: date | None,
    today: date,
    fetch: FetchContext | None = None,
) -> PolicyDecision:
    signals: list[PolicySignal] = []
    page = str(c.source_url)
    desc_url = str(c.description.evidence.source_url)
    text = " ".join(v for v in (c.title.value, c.description.value) if v)

    def add(code: str, sev: Severity, detail: str, ev: Evidence) -> None:
        signals.append(PolicySignal(code=code, severity=sev, detail=detail, evidence=ev))

    text_rules: list[tuple[str, Severity, list[re.Pattern[str]], str, bool]] = [
        ("fee_request", Severity.REJECT, FEE_PATTERNS, "listing asks the applicant to pay", True),
        (
            "credential_harvest",
            Severity.REJECT,
            CREDENTIAL_PATTERNS,
            "listing asks for financial or login credentials",
            True,
        ),
        (
            "urgency_pressure",
            Severity.WARN,
            URGENCY_PATTERNS,
            "pressure tactics in listing text",
            False,
        ),
        (
            "off_channel_contact",
            Severity.WARN,
            OFF_CHANNEL_PATTERNS,
            "asks to move to a messaging app",
            True,
        ),
        (
            "prompt_injection",
            Severity.WARN,
            INJECTION_PATTERNS,
            "page text contains instructions aimed at an AI system; treated as data only",
            False,
        ),
    ]
    for code, sev, patterns, detail, negatable in text_rules:
        m = _scan(patterns, text, honor_negation=negatable)
        if m:
            add(
                code,
                sev,
                detail,
                Evidence.model_validate({"source_url": desc_url, "quote": _quote(text, m)}),
            )

    if c.apply_url.value:
        host = hostname(c.apply_url.value)
        if not c.apply_url.value.lower().startswith("https://"):
            add(
                "insecure_apply_url", Severity.WARN, "apply link is not HTTPS", c.apply_url.evidence
            )
        verdict = classify_domain(host, official_domains)
        registry = fetch.registry_domains if fetch else ()
        if verdict and verdict[0] == "off_domain_apply" and registry:
            if host_matches(host, registry):
                verdict = ("apply_on_registered_official_domain", Severity.INFO)
            else:
                again = classify_domain(host, registry)
                if again and again[1] is Severity.REJECT:
                    verdict = (again[0], again[1])
        if verdict:
            code, sev = verdict
            add(
                code,
                sev,
                f"apply host {host!r} vs official {list(official_domains)}",
                c.apply_url.evidence,
            )
    else:
        add("missing_apply_url", Severity.WARN, "no apply link found", c.apply_url.evidence)

    if fetch and fetch.cross_domain_redirect:
        add(
            "suspicious_redirect",
            Severity.WARN,
            f"source redirected to another domain: {fetch.final_url}",
            Evidence.absent(page),
        )
    if fetch and fetch.discovery_lead:
        add(
            "discovery_lead_only",
            Severity.WARN,
            "found via an aggregator or third-party board; apply only through the "
            "organization's own official page",
            Evidence.absent(page),
        )
    if fetch and fetch.ats_board_verified is False:
        add(
            "ats_board_unverified",
            Severity.WARN,
            "anyone can open a job board under any name; confirm the employer's own site "
            "links to this board, then set board_verified in the registry",
            Evidence.absent(page),
        )
    if c.title.value is None:
        add("missing_title", Severity.WARN, "no title evidence", c.title.evidence)
    if c.organization.value is None:
        add(
            "unverifiable_organization",
            Severity.WARN,
            "organization not stated on page",
            c.organization.evidence,
        )

    if any(s.severity is Severity.REJECT for s in signals):
        status = ReviewStatus.REJECTED
    elif deadline is not None and deadline < today:
        status = ReviewStatus.EXPIRED
    elif any(s.severity is Severity.WARN for s in signals):
        status = ReviewStatus.UNCERTAIN
    else:
        status = ReviewStatus.NEEDS_REVIEW
    return PolicyDecision(status=status, signals=tuple(signals))
