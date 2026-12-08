"""Verification checks shown on the review page, and the overall verification state.

"Verified" is earned only when every check passes: an authoritative, recently
hand-verified source; the apply link on the organization's own registrable domain
(Public Suffix List) or a human-verified job board; HTTPS; no security findings;
complete evidence; and no cross-check disagreement.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import ATS_KINDS, Opportunity, Severity, Source, SourceRole
from opportunity_atlas.matching.crosscheck import CrossCheckResult, CrossCheckStatus
from opportunity_atlas.net.urls import host_matches, hostname, public_suffix, registrable_domain

SOURCE_VERIFICATION_MAX_AGE_DAYS = 365


class VerificationState(StrEnum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    CROSS_CHECK_REQUIRED = "cross_check_required"


class Check(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    label: str
    passed: bool | None  # None = could not be checked
    detail: str


class VerificationResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    state: VerificationState
    checks: tuple[Check, ...]


def verify(
    o: Opportunity, source: Source | None, cross: CrossCheckResult, as_of: date
) -> VerificationResult:
    checks: list[Check] = []

    def add(name: str, label: str, passed: bool | None, detail: str) -> None:
        checks.append(Check(name=name, label=label, passed=passed, detail=detail))

    if source is None:
        add("source_registered", "Source is in the registry", False, f"{o.source_id} unknown")
        return VerificationResult(state=VerificationState.UNVERIFIED, checks=tuple(checks))

    add(
        "source_authoritative",
        "Source is the organization's own official channel",
        source.role is SourceRole.AUTHORITATIVE,
        "authoritative source"
        if source.role is SourceRole.AUTHORITATIVE
        else "discovery lead (aggregator, search, social or third-party board)",
    )
    add(
        "organization_identity",
        "Organization identity recorded",
        bool(source.organization_identity),
        source.organization_identity or "no identity recorded in the registry",
    )
    if source.last_manual_verification is None:
        add(
            "source_manually_verified",
            "Source checked by a human recently",
            False,
            "never manually verified",
        )
    else:
        age = (as_of - source.last_manual_verification).days
        add(
            "source_manually_verified",
            "Source checked by a human recently",
            0 <= age <= SOURCE_VERIFICATION_MAX_AGE_DAYS,
            f"last verified {source.last_manual_verification.isoformat()} ({age} days ago)",
        )

    apply = o.candidate.apply_url.value
    if not apply:
        add("apply_url_official", "Apply link on the official domain", None, "no apply link")
        add("apply_url_https", "Apply link uses HTTPS", None, "no apply link")
    else:
        host = hostname(o.canonical_url)
        reg = registrable_domain(host)
        official_regs = {registrable_domain(d) for d in source.official_domains}
        if source.kind in ATS_KINDS:
            ok = source.board_verified
            detail = (
                f"job board verified via {source.board_verified_evidence}"
                if ok
                else "job board not yet tied to the employer by a human"
            )
        else:
            ok = reg in official_regs
            detail = (
                f"{host} (registrable {reg}, suffix {public_suffix(host)}) "
                f"vs official {sorted(official_regs)}"
            )
        add("apply_url_official", "Apply link on the official domain", ok, detail)
        add(
            "apply_url_https",
            "Apply link uses HTTPS",
            o.canonical_url.startswith("https://"),
            o.canonical_url.split("/", 3)[0] + "//",
        )

    findings = [s for s in o.decision.signals if s.severity is not Severity.INFO]
    add(
        "no_security_findings",
        "No security or policy findings",
        not findings,
        ", ".join(s.code for s in findings) or "none",
    )

    c = o.candidate
    missing = [
        n
        for n, cl in (
            ("title", c.title),
            ("apply link", c.apply_url),
            ("deadline", c.deadline_text),
        )
        if cl.value is None
    ]
    if o.deadline is None and "deadline" not in missing:
        missing.append("deadline (unparseable)")
    add(
        "evidence_complete",
        "Title, apply link and deadline have evidence",
        not missing,
        "missing: " + ", ".join(missing) if missing else "all quoted",
    )

    dl_ev = c.deadline_text.evidence
    if o.deadline is None:
        add("deadline_source", "Deadline read from an official page", False, "no usable deadline")
    else:
        dl_host = hostname(str(dl_ev.source_url))
        on_official = host_matches(dl_host, source.official_domains) or (
            source.kind in ATS_KINDS and source.board_verified
        )
        where = (
            "official announcement document"
            if str(dl_ev.source_url) != str(c.source_url)
            else "the listing page"
        )
        add(
            "deadline_source",
            "Deadline read from an official page",
            on_official,
            f"{o.deadline.isoformat()} from {where} on {dl_host}"
            + (f": \u201c{dl_ev.quote[:120]}\u201d" if dl_ev.quote else ""),
        )

    add(
        "cross_check",
        "Second official source agrees",
        None
        if cross.status is CrossCheckStatus.NOT_AVAILABLE
        else cross.status is CrossCheckStatus.AGREED,
        cross.note,
    )

    if cross.required:
        state = VerificationState.CROSS_CHECK_REQUIRED
    elif all(ch.passed is True for ch in checks if ch.name != "cross_check"):
        state = VerificationState.VERIFIED
    else:
        state = VerificationState.UNVERIFIED
    return VerificationResult(state=state, checks=tuple(checks))
