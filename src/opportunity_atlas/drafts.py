"""Application drafts built only from facts you confirmed and the listing's own words.

No model writes anything here. Every sentence comes from a fixed template filled with
either a confirmed profile field or a quoted listing field, and each is listed with its
source. Where only you can say something true (why you want it, a real example from
your CV), the draft leaves a [[...]] gap instead of inventing it. BackToIt never sends:
it builds an "Open in Gmail" link that opens a compose window, and you press Send.
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from opportunity_atlas.domain.models import Opportunity
from opportunity_atlas.domain.profile import CandidateProfile
from opportunity_atlas.net.urls import hostname, registrable_domain

GAP = re.compile(r"\[\[[^\]]*\]\]")
_EMAIL = re.compile(r"(?i)\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b")
_EMAIL_CUE = re.compile(
    r"(?i)\b(send|submit|e-?mail|apply|applications?)\b[^.]{0,80}\b(to|at|via)\b[^.]{0,20}$"
)
DEGREE_WORDS = {
    "high_school": "secondary school",
    "associate": "diploma",
    "bachelor": "bachelor's",
    "master": "master's",
    "phd": "PhD",
}
FREE_MAIL = frozenset({"gmail.com", "yahoo.com", "outlook.com", "hotmail.com"})


@dataclass(frozen=True)
class Source:
    """Where one sentence of a draft came from."""

    line: str
    kind: str  # listing | profile | you | template
    detail: str


@dataclass(frozen=True)
class ApplyRoute:
    how: str  # email | web | unclear
    to: str | None = None
    quote: str | None = None
    warning: str | None = None


@dataclass
class Draft:
    opportunity_id: str
    route: ApplyRoute
    subject: str
    body: str
    sources: list[Source] = field(default_factory=list)

    @property
    def gaps(self) -> list[str]:
        return GAP.findall(f"{self.subject}\n{self.body}")


def apply_route(o: Opportunity, official_domains: tuple[str, ...]) -> ApplyRoute:
    """How this call wants applications: an email address it states, or its web page.

    An address is only offered when the listing names it next to words like "send to",
    and only trusted when it is on the organisation's official domain.
    """
    c = o.candidate
    text = " ".join(str(x.value or "") for x in (c.description, c.deadline_text, c.apply_url))
    official = {registrable_domain(d) for d in official_domains}
    for m in _EMAIL.finditer(text):
        before = text[max(0, m.start() - 120) : m.start()]
        if not _EMAIL_CUE.search(before):
            continue
        addr = m.group(0).rstrip(".").lower()
        quote = text[max(0, m.start() - 80) : m.end() + 20].strip()
        domain = registrable_domain(addr.rpartition("@")[2])
        if domain in official:
            return ApplyRoute("email", addr, quote)
        why = "a personal email address" if domain in FREE_MAIL else "not the official domain"
        return ApplyRoute(
            "email",
            addr,
            quote,
            f"The call names {addr}, which is {why}. Check it on the official page before"
            " sending anything there.",
        )
    link = c.apply_url.value
    if link:
        try:
            hostname(str(link))
        except ValueError:
            return ApplyRoute("unclear")
        return ApplyRoute("web", str(link), c.apply_url.evidence.quote)
    return ApplyRoute("unclear")


def _skills_in_listing(o: Opportunity, profile: CandidateProfile) -> list[tuple[str, str, str]]:
    """(skill, CV evidence, listing quote) for confirmed skills the listing asks for."""
    text = " ".join(str(x.value or "") for x in (o.candidate.title, o.candidate.description))
    out = []
    for s in profile.skills:
        if not s.evidence:
            continue  # only skills you showed evidence for
        m = re.search(rf"(?i)(?<![\w]){re.escape(s.name)}(?![\w])", text)
        if m:
            out.append((s.name, s.evidence, text[max(0, m.start() - 60) : m.end() + 60].strip()))
    return out[:4]


def build_draft(
    o: Opportunity,
    profile: CandidateProfile,
    official_domains: tuple[str, ...],
    name: str = "",
    today: date | None = None,
) -> Draft:
    today = today or datetime.now(UTC).date()
    c = o.candidate
    route = apply_route(o, official_domains)
    title = str(c.title.value or o.title)
    org = c.organization.value
    sources: list[Source] = []
    lines: list[str] = []

    def add(line: str, kind: str, detail: str) -> None:
        lines.append(line)
        sources.append(Source(line, kind, detail))

    add(
        f"Dear {org} team," if org else "Dear Selection Committee,",
        "listing" if org else "template",
        f'organisation: "{c.organization.evidence.quote}"' if org else "no organisation named",
    )
    deadline = f", which closes on {o.deadline:%-d %B %Y}" if o.deadline else ""
    add(
        f"I am writing to apply for the {title}{deadline}.",
        "listing",
        f'title: "{c.title.evidence.quote}"'
        + (f'; deadline: "{c.deadline_text.evidence.quote}"' if o.deadline else ""),
    )
    if profile.degree_level:
        level = DEGREE_WORDS.get(profile.degree_level.value, profile.degree_level.value)
        subject_area = (
            " in " + " and ".join(profile.fields_of_study[:2]) if profile.fields_of_study else ""
        )
        if profile.graduation_year and profile.graduation_year > today.year:
            who = (
                f"I am a {level} student{subject_area}, expecting to graduate in"
                f" {profile.graduation_year}."
            )
        elif profile.graduation_year:
            who = f"I hold a {level} degree{subject_area} ({profile.graduation_year})."
        else:
            who = f"I am a {level} student or graduate{subject_area}."
            who = f"[[Check this line: {who}]]"
        add(who, "profile", "degree level, field of study and graduation year you confirmed")
    else:
        add(
            "[[One line on what you study or studied, and when you finish(ed).]]",
            "you",
            "your profile has no confirmed degree",
        )
    add(
        "[[One or two sentences on why this opportunity matters to you. BackToIt does not"
        " write this part for you.]]",
        "you",
        "only you know this",
    )
    hits = _skills_in_listing(o, profile)
    if hits:
        names = ", ".join(h[0] for h in hits)
        add(
            f"The call mentions {names}, which my CV shows.",
            "profile",
            "; ".join(f'{h[0]}: CV "{h[1]}" / listing "{h[2]}"' for h in hits),
        )
    add(
        "[[One true example from your CV: a project, job or result, with a number if you"
        " have one.]]",
        "you",
        "BackToIt never invents achievements",
    )
    add(
        "Please find my CV attached. I would be glad to send any further documents.",
        "template",
        "remember to attach your CV yourself",
    )
    add("Thank you for considering my application.", "template", "closing")
    sign = name.strip() or "[[Your full name]]"
    add(
        f"Kind regards,\n{sign}",
        "profile" if name.strip() else "you",
        "the name you typed" if name.strip() else "type your name",
    )
    subject = f"Application: {title}"
    return Draft(o.id, route, subject, "\n\n".join(lines), sources)


def gmail_compose_url(to: str, subject: str, body: str) -> str:
    """A link that opens Gmail's compose window, filled in. Opening it sends nothing."""
    q = urllib.parse.urlencode(
        {"view": "cm", "fs": "1", "to": to, "su": subject, "body": body},
        quote_via=urllib.parse.quote,
    )
    return f"https://mail.google.com/mail/?{q}"


def mailto_url(to: str, subject: str, body: str) -> str:
    q = urllib.parse.urlencode({"subject": subject, "body": body}, quote_via=urllib.parse.quote)
    return f"mailto:{urllib.parse.quote(to, safe='@')}?{q}"
