"""Second-source cross-checks for the facts that matter most.

Compared fields: deadline, fees, funding, visa/work authorization, eligibility
restrictions, and apply URL. When two official sources disagree on any of them the
listing gets ``cross_check_required`` and no confident recommendation is made.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import Opportunity, Source, SourceRole
from opportunity_atlas.matching.eligibility import (
    AUTHORIZED_IN,
    CITIZENS_ONLY,
    COUNTRY_ALIASES,
    GRAD_WINDOW,
    NO_SPONSORSHIP,
    OPEN_TO_COUNTRY,
)
from opportunity_atlas.net.urls import host_matches, hostname
from opportunity_atlas.normalize.dedup import match_key
from opportunity_atlas.policy.scam import FEE_PATTERNS, _scan

CROSS_CHECK_FIELDS = ("deadline", "fee", "funding", "visa_work", "eligibility", "apply_url")

_NO_FEE = re.compile(
    r"(?i)\b(no (?:application |registration )?fee|free to apply|"
    r"(?:is|are) free of charge|no charge)\b"
)
_AMOUNT = re.compile(
    r"(?i)(rwf|frw|usd|us\$|\$|eur|€|gbp|£)\s?(\d{1,3}(?:[,\s]\d{3})+|\d+)(?:\.\d+)?"
    r"|(\d{1,3}(?:[,\s]\d{3})+|\d+)\s?(rwf|frw|usd|eur|gbp)\b"
)
_FULLY_FUNDED = re.compile(r"(?i)\b(fully[- ]funded|full scholarship|full tuition)\b")
_SPONSOR_OFFERED = re.compile(
    r"(?i)\b(visa sponsorship (?:is )?(?:provided|available|offered)|"
    r"(?:we|will) sponsor)\b"
)
_CURRENCY = {
    "frw": "RWF",
    "rwf": "RWF",
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
    "eur": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "£": "GBP",
}


class CrossCheckStatus(StrEnum):
    NOT_AVAILABLE = "not_available"  # no second official source lists it
    AGREED = "agreed"
    DISAGREED = "disagreed"


class FieldComparison(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    field: str
    this_value: str | None
    other_value: str | None
    other_opportunity_id: str
    other_source_id: str
    agrees: bool | None  # None = only one side states it


class CrossCheckResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: CrossCheckStatus
    compared_with: tuple[str, ...] = ()
    comparisons: tuple[FieldComparison, ...] = ()
    primary_id: str | None = None  # the row shown in the feed for this opportunity
    official_match_for_lead: str | None = None  # for a discovery lead: its official row
    note: str = ""

    @property
    def required(self) -> bool:
        return self.status is CrossCheckStatus.DISAGREED


def _text(o: Opportunity) -> str:
    c = o.candidate
    return "\n".join(v for v in (c.title.value, c.description.value) if v)


def facts(o: Opportunity) -> dict[str, str | None]:
    """Normalized, comparable facts. None = this source does not state it."""
    t = _text(o)
    fee: str | None = None
    if _scan(FEE_PATTERNS, t, honor_negation=True):
        fee = "fee required"
    elif _NO_FEE.search(t):
        fee = "no fee"
    amounts = sorted(
        {
            f"{_CURRENCY[(m.group(1) or m.group(4)).lower()]} "
            f"{int(re.sub(r'[^0-9]', '', m.group(2) or m.group(3)))}"
            for m in _AMOUNT.finditer(t)
        }
    )
    funding = (
        ", ".join(amounts) if amounts else ("fully funded" if _FULLY_FUNDED.search(t) else None)
    )
    visa: list[str] = []
    if NO_SPONSORSHIP.search(t):
        visa.append("no sponsorship")
    if _SPONSOR_OFFERED.search(t):
        visa.append("sponsorship offered")
    visa += sorted(
        {
            f"work authorization {COUNTRY_ALIASES[m.group(1).lower()]}"
            for m in AUTHORIZED_IN.finditer(t)
        }
    )
    elig: list[str] = []
    for m in OPEN_TO_COUNTRY.finditer(t):
        elig.append(f"open to {COUNTRY_ALIASES[m.group(1).lower()]}")
    for m in CITIZENS_ONLY.finditer(t):
        word = (m.group(1) or m.group(2) or m.group(3) or "").lower()
        elig.append(f"citizens of {COUNTRY_ALIASES.get(word, word)}")
    gm = GRAD_WINDOW.search(t)
    if gm:
        elig.append(f"graduation {gm.group(1)}-{gm.group(2) or gm.group(1)}")
    return {
        "deadline": o.deadline.isoformat() if o.deadline else None,
        "fee": fee,
        "funding": funding,
        "visa_work": "; ".join(visa) or None,
        "eligibility": "; ".join(sorted(set(elig))) or None,
        "apply_url": o.canonical_url if o.candidate.apply_url.value else None,
    }


def _same(a: Opportunity, b: Opportunity) -> bool:
    if (
        a.candidate.apply_url.value
        and b.candidate.apply_url.value
        and a.canonical_url == b.canonical_url
    ):
        return True
    return bool(match_key(a.title)) and match_key(a.title) == match_key(b.title)


def compare(this: Opportunity, other: Opportunity) -> list[FieldComparison]:
    fa, fb = facts(this), facts(other)
    out = []
    for f in CROSS_CHECK_FIELDS:
        a, b = fa[f], fb[f]
        if a is None and b is None:
            continue
        agrees = None if (a is None or b is None) else a == b
        out.append(
            FieldComparison(
                field=f,
                this_value=a,
                other_value=b,
                other_opportunity_id=other.id,
                other_source_id=other.source_id,
                agrees=agrees,
            )
        )
    return out


def cross_check_all(
    opps: list[Opportunity], sources: dict[str, Source]
) -> dict[str, CrossCheckResult]:
    """Cross-check every listing against matching listings on other official sources."""
    results: dict[str, CrossCheckResult] = {}

    def official(o: Opportunity) -> bool:
        s = sources.get(o.source_id)
        return s is not None and s.role is SourceRole.AUTHORITATIVE

    for o in opps:
        src = sources.get(o.source_id)
        partners = [
            p
            for p in opps
            if p.id != o.id and p.source_id != o.source_id and official(p) and _same(o, p)
        ]
        if src is not None and src.role is SourceRole.DISCOVERY_LEAD:
            match = partners[0] if partners else None
            comps = compare(o, match) if match else []
            results[o.id] = CrossCheckResult(
                status=(
                    CrossCheckStatus.NOT_AVAILABLE
                    if match is None
                    else CrossCheckStatus.DISAGREED
                    if any(c.agrees is False for c in comps)
                    else CrossCheckStatus.AGREED
                ),
                compared_with=(match.id,) if match else (),
                comparisons=tuple(comps),
                primary_id=match.id if match else o.id,
                official_match_for_lead=match.id if match else None,
                note=(
                    "lead matches an official listing; use the official one"
                    if match
                    else "lead has no official listing yet; treat as unconfirmed"
                ),
            )
            continue
        comps = [c for p in partners for c in compare(o, p)]
        if not partners:
            status = CrossCheckStatus.NOT_AVAILABLE
        elif any(c.agrees is False for c in comps):
            status = CrossCheckStatus.DISAGREED
        else:
            status = CrossCheckStatus.AGREED
        group = sorted([o, *partners], key=lambda x: (x.source_id, x.id))
        own = [g for g in group if _apply_on_own_domain(g, sources)]
        primary = (own or group)[0].id
        disagreed = sorted({c.field for c in comps if c.agrees is False})
        results[o.id] = CrossCheckResult(
            status=status,
            compared_with=tuple(p.id for p in partners),
            comparisons=tuple(comps),
            primary_id=primary,
            note=(
                "no second official source lists this opportunity"
                if not partners
                else f"official sources disagree on: {', '.join(disagreed)}"
                if disagreed
                else "second official source agrees on every stated field"
            ),
        )
    return results


def _apply_on_own_domain(o: Opportunity, sources: dict[str, Source]) -> bool:
    s = sources.get(o.source_id)
    return bool(
        s
        and o.candidate.apply_url.value
        and host_matches(hostname(o.canonical_url), s.official_domains)
    )
