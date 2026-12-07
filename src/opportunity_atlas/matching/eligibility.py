"""Deterministic eligibility hard filters.

Each rule reads the listing text, quotes what it matched, and compares it with the
candidate profile. Three outcomes, worded honestly:

* BLOCKED: the listing states a requirement the profile does not meet.
* UNCLEAR: a requirement exists but the profile (or the text) is not specific enough.
* NO_BLOCKER_FOUND: no rule fired. This is not a promise of eligibility.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import ListingCandidate, OpportunityKind
from opportunity_atlas.domain.profile import CandidateProfile, DegreeLevel


class Eligibility(StrEnum):
    NO_BLOCKER_FOUND = "no_blocker_found"
    UNCLEAR = "unclear"
    BLOCKED = "blocked"


class EligibilityFinding(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule: str
    outcome: Eligibility
    detail: str
    quote: str | None = None


class EligibilityResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: Eligibility
    profile_version: int
    findings: tuple[EligibilityFinding, ...] = ()


COUNTRY_ALIASES: dict[str, str] = {
    "us": "US",
    "u.s.": "US",
    "u.s": "US",
    "usa": "US",
    "united states": "US",
    "united states of america": "US",
    "america": "US",
    "uk": "GB",
    "u.k.": "GB",
    "united kingdom": "GB",
    "britain": "GB",
    "great britain": "GB",
    "canada": "CA",
    "germany": "DE",
    "france": "FR",
    "ireland": "IE",
    "netherlands": "NL",
    "india": "IN",
    "singapore": "SG",
    "australia": "AU",
    "japan": "JP",
    "switzerland": "CH",
    "rwanda": "RW",
    "kenya": "KE",
    "uganda": "UG",
    "tanzania": "TZ",
    "nigeria": "NG",
    "ghana": "GH",
    "south africa": "ZA",
    "ethiopia": "ET",
    "egypt": "EG",
    "uae": "AE",
    "united arab emirates": "AE",
}
_COUNTRY_RE = "|".join(sorted((re.escape(k) for k in COUNTRY_ALIASES), key=len, reverse=True))

NO_SPONSORSHIP = re.compile(
    r"(?i)\b(?:(?:not|unable to|cannot|can't|won't|will not|do not|does not|no)\s+"
    r"(?:be\s+able\s+to\s+)?(?:provide|offer|support|sponsor)?\s*(?:visa\s+|immigration\s+|work\s+)?"
    r"sponsor(?:ship|ing)?|without\s+(?:the\s+need\s+for\s+)?(?:current\s+or\s+future\s+)?"
    r"(?:visa\s+)?sponsorship)\b"
)
AUTHORIZED_IN = re.compile(
    rf"(?i)\b(?:must|need to|required to)\s+be\s+(?:legally\s+)?(?:authori[sz]ed|eligible)\s+to\s+"
    rf"work\s+in\s+(?:the\s+)?({_COUNTRY_RE})\b"
)
CITIZENS_ONLY = re.compile(
    rf"(?i)\b(?:(?:must\s+be\s+(?:a\s+)?)({_COUNTRY_RE})\s+citizens?(?:hip)?|({_COUNTRY_RE})\s+"
    rf"citizens?\s+only|({_COUNTRY_RE})\s+citizenship\s+(?:is\s+)?required)\b"
)
OPEN_TO_COUNTRY = re.compile(
    rf"(?i)\b(?:open\s+(?:only\s+)?to|only\s+for|restricted\s+to)\s+(?:students?\s+|residents?\s+|"
    rf"applicants?\s+|nationals?\s+|citizens?\s+)?(?:from\s+|of\s+|in\s+)?(?:the\s+)?({_COUNTRY_RE})\b"
)
GRAD_WINDOW = re.compile(
    r"(?i)\bgraduat\w*[^.\n]{0,60}?\b((?:19|20)\d{2})\b(?:\s*(?:-|\u2013|to|and|or|through)\s*"
    r"(?:\w+\s+)?((?:19|20)\d{2}))?"
)
DEGREE_ONLY = re.compile(
    r"(?i)\b(?:(phd|ph\.d\.|doctoral|master'?s|graduate|undergraduate|bachelor'?s)\s+"
    r"(?:students?|candidates?)\s+only|must\s+be\s+(?:currently\s+)?(?:enrolled|pursuing)\s+(?:in\s+)?"
    r"(?:a\s+)?(phd|ph\.d\.|doctoral|master'?s|bachelor'?s|undergraduate)\b)"
)
_DEGREE_WORDS: dict[str, set[DegreeLevel]] = {
    "phd": {DegreeLevel.PHD},
    "ph.d.": {DegreeLevel.PHD},
    "doctoral": {DegreeLevel.PHD},
    "master's": {DegreeLevel.MASTER},
    "masters": {DegreeLevel.MASTER},
    "graduate": {DegreeLevel.MASTER, DegreeLevel.PHD},
    "bachelor's": {DegreeLevel.BACHELOR},
    "bachelors": {DegreeLevel.BACHELOR},
    "undergraduate": {DegreeLevel.BACHELOR, DegreeLevel.ASSOCIATE},
}
REMOTE = re.compile(r"(?i)\bremote\b")


def _cc(word: str | None) -> str | None:
    return COUNTRY_ALIASES.get(word.lower().strip()) if word else None


def _text(c: ListingCandidate) -> str:
    return "\n".join(v for v in (c.title.value, c.location.value, c.description.value) if v)


def _quote(text: str, m: re.Match[str]) -> str:
    return text[max(0, m.start() - 20) : m.end() + 20].strip()


def check(c: ListingCandidate, p: CandidateProfile) -> EligibilityResult:
    text = _text(c)
    findings: list[EligibilityFinding] = []

    def add(rule: str, outcome: Eligibility, detail: str, m: re.Match[str] | None = None) -> None:
        findings.append(
            EligibilityFinding(
                rule=rule, outcome=outcome, detail=detail, quote=_quote(text, m) if m else None
            )
        )

    if c.kind is not OpportunityKind.UNKNOWN and c.kind not in p.wanted_kinds:
        add("kind", Eligibility.BLOCKED, f"{c.kind.value} is not in wanted_kinds")

    m = NO_SPONSORSHIP.search(text)
    if m:
        if p.needs_sponsorship is True:
            add("sponsorship", Eligibility.BLOCKED, "listing offers no visa sponsorship", m)
        elif p.needs_sponsorship is None:
            add("sponsorship", Eligibility.UNCLEAR, "no sponsorship; profile does not say", m)

    for m in AUTHORIZED_IN.finditer(text):
        cc = _cc(m.group(1))
        if cc in p.work_authorized_in:
            continue
        outcome = Eligibility.BLOCKED if p.work_authorized_in else Eligibility.UNCLEAR
        add("work_authorization", outcome, f"requires authorization to work in {cc}", m)

    m = CITIZENS_ONLY.search(text)
    if m:
        cc = _cc(m.group(1) or m.group(2) or m.group(3))
        if cc not in p.citizenships:
            outcome = Eligibility.BLOCKED if p.citizenships else Eligibility.UNCLEAR
            add("citizenship", outcome, f"requires {cc} citizenship", m)

    m = OPEN_TO_COUNTRY.search(text)
    if m:
        cc = _cc(m.group(1))
        held = set(p.citizenships) | set(p.work_authorized_in)
        if cc not in held:
            outcome = Eligibility.BLOCKED if held else Eligibility.UNCLEAR
            add("country_restriction", outcome, f"open only to {cc}", m)

    m = GRAD_WINDOW.search(text)
    if m:
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        lo, hi = min(lo, hi), max(lo, hi)
        if p.graduation_year is None:
            add("graduation", Eligibility.UNCLEAR, f"graduation {lo}-{hi}; profile has no year", m)
        elif not lo <= p.graduation_year <= hi:
            add(
                "graduation",
                Eligibility.BLOCKED,
                f"graduation {lo}-{hi}, profile says {p.graduation_year}",
                m,
            )

    m = DEGREE_ONLY.search(text)
    if m:
        word = (m.group(1) or m.group(2) or "").lower().replace("\u2019", "'")
        allowed = _DEGREE_WORDS.get(word, set())
        if p.degree_level is None:
            add("degree", Eligibility.UNCLEAR, f"restricted to {word} students", m)
        elif allowed and p.degree_level not in allowed:
            add("degree", Eligibility.BLOCKED, f"restricted to {word} students", m)

    loc = c.location.value or ""
    if loc and p.acceptable_countries:
        loc_cc = {
            cc
            for x in re.finditer(rf"\b(?:{_COUNTRY_RE})\b", loc, re.I)
            if (cc := _cc(x.group(0))) is not None
        }
        if loc_cc and not loc_cc & set(p.acceptable_countries):
            if REMOTE.search(loc) and not p.remote_ok:
                add("location", Eligibility.BLOCKED, f"remote role limited to {sorted(loc_cc)}")
            elif not REMOTE.search(loc):
                add(
                    "location", Eligibility.UNCLEAR, f"location {loc!r} not in acceptable_countries"
                )
            else:
                add("location", Eligibility.UNCLEAR, f"remote, limited to {sorted(loc_cc)}")
    elif REMOTE.search(loc) and not p.remote_ok:
        add("location", Eligibility.BLOCKED, "remote role, profile says remote_ok = false")

    if any(f.outcome is Eligibility.BLOCKED for f in findings):
        outcome = Eligibility.BLOCKED
    elif findings:
        outcome = Eligibility.UNCLEAR
    else:
        outcome = Eligibility.NO_BLOCKER_FOUND
    return EligibilityResult(
        outcome=outcome, profile_version=p.profile_version, findings=tuple(findings)
    )
