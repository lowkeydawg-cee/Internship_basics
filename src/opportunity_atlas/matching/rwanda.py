"""Rwanda relevance: every listing gets exactly one explicit category, with evidence.

Categories, in precedence order:

1. RWANDA_BASED: the opportunity takes place in Rwanda.
2. RWANDA_LINKED_INTERNATIONAL: based elsewhere, but tied to Rwanda (fieldwork, an
   office or partner in Rwanda, or offered by a Rwandan organization).
3. RWANDAN_ELIGIBLE_ABROAD: based elsewhere, and its eligibility explicitly includes
   Rwanda or a group Rwanda belongs to (East African Community, Commonwealth, ...).
4. GENERAL_INTERNATIONAL: none of the above. Hidden from the default feed.

"Open to all nationalities" is deliberately GENERAL_INTERNATIONAL: it is not a Rwanda
link, and counting it would turn the default feed into a global scraper.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from opportunity_atlas.domain.models import ListingCandidate, Source


class RwandaRelevance(StrEnum):
    RWANDA_BASED = "rwanda_based"
    RWANDA_LINKED_INTERNATIONAL = "rwanda_linked_international"
    RWANDAN_ELIGIBLE_ABROAD = "rwandan_eligible_abroad"
    GENERAL_INTERNATIONAL = "general_international"


DEFAULT_FEED = frozenset(
    {
        RwandaRelevance.RWANDA_BASED,
        RwandaRelevance.RWANDA_LINKED_INTERNATIONAL,
        RwandaRelevance.RWANDAN_ELIGIBLE_ABROAD,
    }
)

LABELS = {
    RwandaRelevance.RWANDA_BASED: "Rwanda-based",
    RwandaRelevance.RWANDA_LINKED_INTERNATIONAL: "Rwanda-linked international",
    RwandaRelevance.RWANDAN_ELIGIBLE_ABROAD: "Rwandan-eligible abroad",
    RwandaRelevance.GENERAL_INTERNATIONAL: "General international",
}


class RelevanceDecision(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    category: RwandaRelevance
    rule: str
    field: str | None = None  # which listing field the quote came from
    quote: str | None = None
    note: str

    @property
    def in_default_feed(self) -> bool:
        return self.category in DEFAULT_FEED


# Places in Rwanda (city, district and former province names commonly used in listings).
RW_PLACES = (
    "rwanda",
    "kigali",
    "gasabo",
    "kicukiro",
    "nyarugenge",
    "huye",
    "butare",
    "musanze",
    "ruhengeri",
    "rubavu",
    "gisenyi",
    "rusizi",
    "cyangugu",
    "nyagatare",
    "muhanga",
    "gitarama",
    "rwamagana",
    "karongi",
    "kibuye",
    "nyanza",
    "bugesera",
    "kayonza",
    "rulindo",
    "gicumbi",
    "nyamagabe",
    "kirehe",
    "ngoma",
    "burera",
    "nyabihu",
)
_PLACE = re.compile(r"(?i)\b(" + "|".join(RW_PLACES) + r")\b")
_RW_WORD = re.compile(r"(?i)\b(rwanda|rwandan|rwandans|kigali)\b")

# Groups Rwanda belongs to, for eligibility statements.
RW_GROUPS = (
    r"east african community",
    r"\beac\b",
    r"east africa",
    r"great lakes region",
    r"sub-saharan africa",
    r"african (?:countries|nationals|citizens|students|applicants)",
    r"africa",
    r"commonwealth",
    r"francophon(?:e|ie)",
    r"least developed countries",
    r"\bldcs?\b",
)
_GROUP = re.compile(r"(?i)(" + "|".join(RW_GROUPS) + r")")

_ELIGIBILITY_CONTEXT = re.compile(
    r"(?i)\b(open to|eligible|eligibility|citizens? of|nationals? of|students? from|"
    r"applicants? from|residents? of|candidates? from|for students in|available to)\b"
)
_LINK_CONTEXT = re.compile(
    r"(?i)\b(fieldwork|field work|based in|office in|offices in|partnership|partner|"
    r"in collaboration|deployment|placement in|project in|programme in|program in|"
    r"travel to|work in|research in|hosted in|campus in)\b"
)
# Government study loans ("inguzanyo yo kwiga" in Kinyarwanda) fund study in Rwanda.
_DOMESTIC_LOAN = re.compile(r"(?i)\b(study loans?|inguzanyo)\b")
_ALL_NATIONALITIES = re.compile(
    r"(?i)\b(all nationalities|any nationality|worldwide|international applicants|"
    r"applicants from all countries|open to everyone)\b"
)


def _quote(text: str, m: re.Match[str]) -> str:
    start = max(0, m.start() - 60)
    end = min(len(text), m.end() + 60)
    return text[start:end].strip()


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?\n])\s+", text) if s.strip()]


def classify(c: ListingCandidate, source: Source | None = None) -> RelevanceDecision:
    location = c.location.value or ""
    body = "\n".join(v for v in (c.title.value, c.description.value) if v)

    # 1. Location says Rwanda.
    m = _PLACE.search(location)
    if m:
        return RelevanceDecision(
            category=RwandaRelevance.RWANDA_BASED,
            rule="location_in_rwanda",
            field="location",
            quote=location,
            note=f"location names {m.group(1)}",
        )

    sentences = _sentences(body)
    eligibility_hits: list[str] = []
    link_hits: list[str] = []
    for sent in sentences:
        if not _RW_WORD.search(sent) and not _PLACE.search(sent):
            continue
        if _ELIGIBILITY_CONTEXT.search(sent):
            eligibility_hits.append(sent)
        else:
            link_hits.append(sent)

    # 1b. No location, but the title or text places it in Rwanda.
    if not location:
        for sent in link_hits:
            pm = _PLACE.search(sent)
            if pm and re.search(rf"(?i)\b(in|at|based in)\s+{re.escape(pm.group(1))}\b", sent):
                return RelevanceDecision(
                    category=RwandaRelevance.RWANDA_BASED,
                    rule="text_places_in_rwanda",
                    field="description",
                    quote=sent[:240],
                    note=f"text places the opportunity in {pm.group(1)}",
                )
        loan = _DOMESTIC_LOAN.search(body)
        if loan and source is not None and source.country == "RW":
            return RelevanceDecision(
                category=RwandaRelevance.RWANDA_BASED,
                rule="domestic_study_loan",
                field="title",
                quote=_quote(body, loan),
                note="a Rwandan government study loan is for study in Rwanda",
            )
        if source is not None and source.relevance_hint:
            return RelevanceDecision(
                category=RwandaRelevance(source.relevance_hint),
                rule="source_relevance_hint",
                field="source",
                quote=source.rwanda_relevance_evidence,
                note="no location stated; the registry records what this source publishes",
            )
        if source is not None and source.country == "RW":
            return RelevanceDecision(
                category=RwandaRelevance.RWANDA_BASED,
                rule="rwandan_source_no_location",
                field="source",
                quote=source.rwanda_relevance_evidence,
                note="no location stated; source is a Rwandan organization in the registry",
            )

    # 2. Based elsewhere but linked to Rwanda.
    for sent in link_hits:
        return RelevanceDecision(
            category=RwandaRelevance.RWANDA_LINKED_INTERNATIONAL,
            rule="text_links_to_rwanda",
            field="description",
            quote=sent[:240],
            note="based outside Rwanda; the listing ties it to Rwanda"
            + (" (fieldwork, office or partnership)" if _LINK_CONTEXT.search(sent) else ""),
        )
    if source is not None and source.country == "RW":
        return RelevanceDecision(
            category=RwandaRelevance.RWANDA_LINKED_INTERNATIONAL,
            rule="rwandan_source_abroad",
            field="location",
            quote=location or None,
            note="offered by a Rwandan organization, located outside Rwanda",
        )

    # 3. Eligibility explicitly includes Rwanda or a group Rwanda belongs to.
    if eligibility_hits:
        return RelevanceDecision(
            category=RwandaRelevance.RWANDAN_ELIGIBLE_ABROAD,
            rule="eligibility_names_rwanda",
            field="description",
            quote=eligibility_hits[0][:240],
            note="eligibility explicitly includes Rwanda",
        )
    for sent in sentences:
        gm = _GROUP.search(sent)
        if gm and _ELIGIBILITY_CONTEXT.search(sent):
            return RelevanceDecision(
                category=RwandaRelevance.RWANDAN_ELIGIBLE_ABROAD,
                rule="eligibility_names_group_with_rwanda",
                field="description",
                quote=sent[:240],
                note=f"eligibility includes '{gm.group(1)}', a group Rwanda belongs to",
            )

    # 4. Everything else.
    am = _ALL_NATIONALITIES.search(body)
    return RelevanceDecision(
        category=RwandaRelevance.GENERAL_INTERNATIONAL,
        rule="open_to_all" if am else "no_rwanda_link",
        field="description" if am else None,
        quote=_quote(body, am) if am else None,
        note=(
            "open to all nationalities, with no specific Rwanda link"
            if am
            else "no Rwanda link found in location, title, description or source registry"
        ),
    )
