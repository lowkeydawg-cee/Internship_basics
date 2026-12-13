"""Turn inbox messages into tracker updates, with evidence and safety checks.

For every message it decides three things, all with fixed rules (no model):

1. Which tracked application it is about, and how sure that is (sender domain,
   organisation name, listing title; several listings from one organisation are told
   apart by title, or sent to you to check).
2. What kind of reply it is: offer, interview, rejection, a request for something,
   or just "we received your application". The sentence that decided it is quoted.
3. Whether it looks fake: lookalike sender domains, fee or password requests, links to
   lookalike sites, or "the organisation" writing from a personal address.

Only sure, safe, forward steps change the tracker. Everything else waits for you.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from opportunity_atlas.applications import Application
from opportunity_atlas.domain.models import Opportunity, Severity
from opportunity_atlas.mail.messages import MailMessage
from opportunity_atlas.net.urls import hostname, registrable_domain
from opportunity_atlas.policy.scam import (
    CREDENTIAL_PATTERNS,
    FEE_PATTERNS,
    KNOWN_ATS_DOMAINS,
    _scan,
    classify_domain,
)


class ReplyKind(StrEnum):
    OFFER = "offer"
    INTERVIEW = "interview"
    REJECTION = "rejection"
    NEEDS_ACTION = "needs_action"
    RECEIVED = "received"
    OTHER = "other"


KIND_LABELS = {
    ReplyKind.OFFER: "Offer or award",
    ReplyKind.INTERVIEW: "Interview or next round",
    ReplyKind.REJECTION: "Not selected",
    ReplyKind.NEEDS_ACTION: "They ask you for something",
    ReplyKind.RECEIVED: "Application received",
    ReplyKind.OTHER: "Message from them",
}


class Decision(StrEnum):
    UPDATED = "updated"  # the tracker was moved forward
    NOTED = "noted"  # matched and recorded; nothing to change
    REVIEW = "review"  # you decide
    SUSPICIOUS = "suspicious"  # looks fake: never acted on


_I = re.IGNORECASE
_OUTCOME = (
    r"(application|candidacy|candidature|selected|shortlisted|successful|proceed"
    r"|move forward|moving forward|position|offer you|award)"
)
REJECTION = [
    re.compile(r"\bunfortunately\b[^.!?]{0,200}\b" + _OUTCOME, _I),
    re.compile(
        r"\b(regret to (inform|let you know|advise)|not (been )?(selected|shortlisted|successful)"
        r"|were unsuccessful|was unsuccessful|decided (to|not to) (move|proceed|pursue)[^.]{0,40}"
        r"(other|further)|will not be (moving|proceeding) forward"
        r"|(position|role) has (now )?been filled)",
        _I,
    ),
    re.compile(r"\b(malheureusement|nous regrettons|n'a pas été retenue?|pas été sélectionné)", _I),
]
OFFER = [
    re.compile(
        r"\b(pleased|delighted|happy|glad) to (offer|inform you that you (have been|were) "
        r"(selected|awarded|accepted|admitted))|\boffer letter\b|\bletter of (offer|award)\b"
        r"|\byou (have been|were|'ve been) (awarded|accepted|admitted)\b"
        r"|\bcongratulations\b[^.!?]{0,120}\b(selected|awarded|accepted|admitted|successful)\b",
        _I,
    ),
    re.compile(r"\b(nous avons le plaisir de vous (offrir|informer)|félicitations)", _I),
]
INTERVIEW = [
    re.compile(
        r"\b(interview|entretien)\b[^.!?]{0,120}\b(invite|invited|invitation|schedule|slot"
        r"|available|availability|zoom|teams|google meet|calendly)|\b(invite|invited|invitation"
        r"|shortlisted|selected|schedule)\b[^.!?]{0,80}\b(interview|entretien)\b",
        _I,
    ),
    re.compile(r"\b(you have been|you've been|you were) shortlisted\b", _I),
]
NEEDS_ACTION = [
    re.compile(
        r"\b(please|kindly|we need you to|you are required to)\b[^.!?]{0,80}\b(send|submit|upload"
        r"|provide|complete|fill|confirm|sign|share)\b",
        _I,
    ),
    re.compile(r"\b(missing|outstanding|incomplete) (document|information|item)s?\b", _I),
    re.compile(r"\b(online )?(assessment|aptitude test|coding test|written test|exam)\b", _I),
    re.compile(r"\bveuillez\b[^.!?]{0,60}\b(envoyer|soumettre|compléter|confirmer)\b", _I),
]
RECEIVED = [
    re.compile(
        r"\b(we have|we've|we) received your (application|submission|candidature)"
        r"|thank you for (your application|applying|your interest)"
        r"|application (has been |was )?(received|submitted successfully)"
        r"|this is an automated (message|response|email)",
        _I,
    ),
    re.compile(r"\bnous avons bien reçu votre (candidature|dossier)", _I),
]
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n{1,}")
_INTERVIEW_WORD = re.compile(r"\b(interview|entretien|shortlist)", _I)

FREE_MAIL = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.fr",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "icloud.com",
        "proton.me",
        "protonmail.com",
        "aol.com",
        "gmx.com",
        "mail.com",
    }
)
# Applicant-tracking systems send mail for many employers from their own domains.
ATS_MAIL_DOMAINS = frozenset(
    {
        "greenhouse-mail.io",
        "greenhouse.io",
        "lever.co",
        "hire.lever.co",
        "myworkday.com",
        "myworkdayjobs.com",
        "smartrecruiters.com",
        "ashbyhq.com",
        "workablemail.com",
        "workable.com",
        "icims.com",
        "jobvite.com",
    }
)
RANK = {"saved": 0, "applied": 1, "replied": 2, "interview": 3, "offer": 4}
TARGET = {
    ReplyKind.OFFER: "offer",
    ReplyKind.INTERVIEW: "interview",
    ReplyKind.REJECTION: "rejected",
    ReplyKind.NEEDS_ACTION: "replied",
    ReplyKind.RECEIVED: "applied",
    ReplyKind.OTHER: "replied",
}
_STOP = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "from",
        "your",
        "our",
        "this",
        "that",
        "into",
        "call",
        "internship",
        "internships",
        "programme",
        "program",
        "scholarship",
        "scholarships",
        "opportunity",
        "opportunities",
        "edition",
        "application",
        "position",
        "role",
        "job",
        "jobs",
    ]
)


@dataclass(frozen=True)
class Tracked:
    """What the reader needs to know about one tracked application."""

    opportunity_id: str
    status: str
    title: str
    organization: str
    domains: tuple[str, ...]  # registrable domains the organisation writes from


@dataclass
class Finding:
    key: str
    message: MailMessage
    kind: ReplyKind
    decision: Decision
    quote: str
    opportunity_id: str | None = None
    new_status: str | None = None
    reasons: list[str] = field(default_factory=list)
    also: list[str] = field(default_factory=list)  # other listings it could be about


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", s.lower()).split())


def _tokens(s: str) -> set[str]:
    return {t for t in _norm(s).split() if len(t) >= 4 and t not in _STOP and not t.isdigit()}


def tracked_from(
    apps: Mapping[str, Application],
    opps: Mapping[str, Opportunity],
    official: Mapping[str, tuple[str, ...]],
) -> list[Tracked]:
    """Build the reader's view of every application that can still get a reply."""
    out: list[Tracked] = []
    for a in apps.values():
        o = opps.get(a.opportunity_id)
        if o is None or a.status == "withdrawn":
            continue
        c = o.candidate
        hosts = list(official.get(o.source_id, ()))
        for url in (c.apply_url.value, o.canonical_url):
            if url:
                with contextlib.suppress(ValueError):
                    hosts.append(hostname(str(url)))
        domains = {
            registrable_domain(h)
            for h in hosts
            if h and registrable_domain(h) not in KNOWN_ATS_DOMAINS
        }
        out.append(
            Tracked(
                opportunity_id=o.id,
                status=a.status,
                title=str(c.title.value or o.title or ""),
                organization=str(c.organization.value or o.organization or ""),
                domains=tuple(sorted(domains)),
            )
        )
    return out


def classify(text: str, subject: str) -> tuple[ReplyKind, str]:
    """The reply kind and the sentence that decided it."""
    found: dict[ReplyKind, str] = {}
    for sentence in [*_SENTENCE.split(text), subject]:
        s = " ".join(sentence.split())
        if not s:
            continue
        if any(p.search(s) for p in REJECTION):
            found.setdefault(ReplyKind.REJECTION, s)
        elif any(p.search(s) for p in OFFER) and not _INTERVIEW_WORD.search(s):
            found.setdefault(ReplyKind.OFFER, s)
        elif any(p.search(s) for p in INTERVIEW):
            found.setdefault(ReplyKind.INTERVIEW, s)
        elif any(p.search(s) for p in NEEDS_ACTION):
            found.setdefault(ReplyKind.NEEDS_ACTION, s)
        elif any(p.search(s) for p in RECEIVED):
            found.setdefault(ReplyKind.RECEIVED, s)
    for kind in (
        ReplyKind.OFFER,
        ReplyKind.INTERVIEW,
        ReplyKind.REJECTION,
        ReplyKind.NEEDS_ACTION,
        ReplyKind.RECEIVED,
    ):
        if kind in found:
            return kind, found[kind][:240]
    first = next((x.strip() for x in _SENTENCE.split(text) if x.strip()), subject)
    return ReplyKind.OTHER, " ".join(first.split())[:240]


def _match(m: MailMessage, t: Tracked) -> tuple[int, list[str]]:
    """Score how well ``m`` fits ``t``. Only the organisation's own domain (or a hiring
    system plus the organisation's name) can make a match sure enough to act on."""
    sender_domain = registrable_domain(m.sender_host)
    head = _norm(f"{m.sender_name} {m.subject}")
    body = _norm(m.text[:4000])
    score, why = 0, []
    if sender_domain in t.domains:
        score += 3
        why.append(f"sent from {sender_domain}, the organisation's own domain")
    org = _norm(t.organization)
    if len(org) >= 4 and (org in head or org in body):
        score += 2
        why.append(f'names the organisation "{t.organization}"')
    title = _norm(t.title)
    tt = _tokens(t.title)
    subj = _tokens(m.subject) | _tokens(m.text[:1500])
    if (len(title) >= 8 and (title in head or title in body)) or (
        len(tt) >= 2 and len(tt & subj) / len(tt) >= 0.7
    ):
        score += 2
        why.append("names this listing")
    if sender_domain in ATS_MAIL_DOMAINS and score >= 2:
        score += 1
        why.append(f"sent through {sender_domain}, a hiring system the organisation uses")
    return score, why


def _sure(sender_domain: str, t: Tracked, why: list[str]) -> bool:
    if sender_domain in t.domains:
        return True
    return sender_domain in ATS_MAIL_DOMAINS and any("organisation" in w for w in why)


def _safety(m: MailMessage, t: Tracked | None, kind: ReplyKind) -> tuple[bool, bool, list[str]]:
    """(suspicious, caution, reasons). Suspicious mail is never acted on."""
    reasons: list[str] = []
    suspicious = caution = False
    sender_host = m.sender_host
    official = t.domains if t else ()
    if official:
        hit = classify_domain(sender_host, official)
        if hit and hit[1] is Severity.REJECT:
            suspicious = True
            reasons.append(f"sender {sender_host} imitates {', '.join(official)} ({hit[0]})")
        for link in m.links:
            try:
                h = hostname(link)
            except ValueError:
                continue
            hit = classify_domain(h, official)
            if hit and hit[1] is Severity.REJECT:
                suspicious = True
                reasons.append(f"link goes to {h}, which imitates the real site ({hit[0]})")
                break
    text = f"{m.subject}\n{m.text}"
    for name, patterns in (
        ("asks for money", FEE_PATTERNS),
        ("asks for passwords or bank details", CREDENTIAL_PATTERNS),
    ):
        hit_m = _scan(patterns, text, honor_negation=True)
        if hit_m:
            suspicious = True
            reasons.append(
                f'{name}: "{text[max(0, hit_m.start() - 30) : hit_m.end() + 30].strip()}"'
            )
    if (
        registrable_domain(sender_host) in FREE_MAIL
        and kind in (ReplyKind.OFFER, ReplyKind.INTERVIEW, ReplyKind.NEEDS_ACTION)
        and not suspicious
    ):
        caution = True
        reasons.append(f"sent from a personal address ({sender_host}), not the organisation's")
    return suspicious, caution, reasons


def read_inbox(
    messages: Iterable[MailMessage], tracked: list[Tracked], own_address: str = ""
) -> list[Finding]:
    """Findings for messages about tracked applications, oldest first.

    Mail that matches no application is skipped and nothing about it is kept.
    """
    status = {t.opportunity_id: t.status for t in tracked}
    findings: list[Finding] = []
    for m in sorted(messages, key=lambda x: x.received_at):
        if own_address and m.sender == own_address.lower():
            continue
        scored = sorted(((*_match(m, t), t) for t in tracked), key=lambda x: x[0], reverse=True)
        scored = [x for x in scored if x[0] >= 2]
        sender_domain = registrable_domain(m.sender_host)
        if not scored:
            continue
        best_score, why, best = scored[0]
        ties = [x[2].opportunity_id for x in scored[1:] if x[0] == best_score]
        kind, quote = classify(m.text, m.subject)
        suspicious, caution, safety = _safety(m, best, kind)
        f = Finding(
            m.key, m, kind, Decision.NOTED, quote, best.opportunity_id, None, why + safety, ties
        )
        target = TARGET[kind]
        current = status[best.opportunity_id]
        if suspicious:
            f.decision = Decision.SUSPICIOUS
        elif ties:
            f.decision = Decision.REVIEW
            f.new_status = target
            f.reasons.append("matches more than one of your applications")
        elif not _sure(sender_domain, best, why) or caution or kind is ReplyKind.OTHER:
            f.decision = Decision.REVIEW
            f.new_status = target if target != current else None
            if not _sure(sender_domain, best, why):
                f.reasons.append("only the name matches, not the sender's domain")
        elif current in ("rejected", "withdrawn"):
            f.decision = Decision.NOTED
        elif kind is ReplyKind.REJECTION and current == "offer":
            f.decision = Decision.REVIEW  # never take back an offer by itself
            f.new_status = target
        elif kind is ReplyKind.REJECTION or RANK.get(target, 0) > RANK.get(current, 0):
            f.decision = Decision.UPDATED
            f.new_status = target
            status[best.opportunity_id] = target
        if f.decision is not Decision.UPDATED and f.new_status == current:
            f.new_status = None
        findings.append(f)
    return findings
