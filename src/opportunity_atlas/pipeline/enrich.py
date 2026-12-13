"""Read deadlines from the official announcement a listing links to.

Only for sources with ``read_linked_documents``. A linked document is fetched only when
it is on one of the source's official domains and inside its allowed paths, through the
same polite, SSRF-guarded fetcher as the listing page. The document's text is untrusted
data: it can supply a date with a quote, nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from opportunity_atlas.adapters.ocr import ocr_pdf
from opportunity_atlas.adapters.pdf_text import MAX_PDF_BYTES, extract_pdf_text, looks_like_pdf
from opportunity_atlas.documents.requirements import requirements_section
from opportunity_atlas.domain.models import Claim, Evidence, ListingCandidate, Source
from opportunity_atlas.net.http import FetchError, FetchResult
from opportunity_atlas.net.urls import UnsafeUrlError, host_matches, hostname, path_allowed
from opportunity_atlas.normalize.deadline_mentions import find_deadlines
from opportunity_atlas.policy.scam import FEE_PATTERNS, INJECTION_PATTERNS, _quote, _scan

MAX_DOCUMENTS_PER_RUN = 25


class DocumentFetcher(Protocol):
    def get(self, url: str, min_interval: float = ..., max_bytes: int = ...) -> FetchResult: ...


@dataclass(frozen=True)
class Enriched:
    candidate: ListingCandidate
    notes: tuple[str, ...] = ()
    # The document holds text that tries to instruct an AI, or asks for a fee: the
    # listing is held as uncertain however clean its listing card looks.
    suspicious: bool = False


def _official_document(source: Source, url: str) -> str | None:
    """Why ``url`` may not be followed, or None when it may."""
    try:
        host = hostname(url)
    except UnsafeUrlError:
        return "unsafe link"
    if not url.startswith("https://"):
        return "link is not HTTPS"
    if not host_matches(host, source.official_domains):
        return f"{host} is not an official domain of {source.id}"
    if not path_allowed(url, source.allowed_paths):
        return "link is outside the source's allowed paths"
    return None


def read_deadline_from_document(
    c: ListingCandidate, source: Source, fetcher: DocumentFetcher
) -> Enriched:
    url = c.apply_url.value
    if c.deadline_text.value is not None or not url:
        return Enriched(c)
    refused = _official_document(source, url)
    if refused:
        return Enriched(c, (f"announcement not read: {refused}",))
    try:
        result = fetcher.get(url, source.min_interval_seconds, MAX_PDF_BYTES)
    except FetchError as exc:
        return Enriched(c, (f"announcement could not be fetched: {exc}"[:300],))
    if not looks_like_pdf(result.content, result.content_type):
        return Enriched(c, ("linked announcement is not a PDF; deadline not read",))
    pdf = extract_pdf_text(result.content)
    if pdf.error:
        return Enriched(c, (f"announcement PDF: {pdf.error}",))
    text = pdf.text or ""
    notes: tuple[str, ...] = ()
    if len(text.strip()) < 20:
        ocr = ocr_pdf(result.content)
        if ocr.text is None:
            return Enriched(
                c,
                (
                    "announcement PDF is a scanned image with no text layer; "
                    f"{ocr.error}; read the deadline on the official PDF yourself",
                ),
            )
        text = ocr.text
        notes += (
            f"announcement PDF is a scan: read by text recognition ({ocr.pages} pages);"
            " OCR can misread, so confirm the date and documents on the PDF itself",
        )
    found = find_deadlines(text)
    notes += tuple(f"announcement PDF: {n}" for n in found.notes)
    injection = _scan(INJECTION_PATTERNS, text)
    suspicious = injection is not None
    if injection:
        q = " ".join(_quote(text, injection, 30).split())[:120]
        notes += (
            f"prompt_injection in announcement PDF: \u201c{q}\u201d; the document is treated "
            "as data only and the listing is held for review",
        )
    # An official announcement may state a real fee (a university's own application
    # fee). That is a fact to check, not a scam signal, so it is shown, not penalized.
    fee = _scan(FEE_PATTERNS, text, honor_negation=True)
    if fee:
        q = " ".join(_quote(text, fee, 50).split())[:160]
        notes += (
            f"fee mentioned in announcement PDF: \u201c{q}\u201d; "
            "confirm on the official page who charges it",
        )
    if pdf.truncated:
        notes += (f"announcement PDF: only the first {pdf.pages_read} pages were read",)
    update: dict[str, Claim] = {}
    section = requirements_section(text)
    if section is not None and not suspicious:
        update["requirements"] = Claim(
            value=section[0],
            evidence=Evidence.model_validate({"source_url": result.final_url, "quote": section[1]}),
        )
    if found.value is not None and found.raw is not None and found.quote is not None:
        update["deadline_text"] = Claim(
            value=found.raw,
            evidence=Evidence.model_validate(
                {"source_url": result.final_url, "quote": found.quote}
            ),
        )
    return Enriched(c.model_copy(update=update) if update else c, notes, suspicious)


def enrich_candidates(
    candidates: list[ListingCandidate], source: Source, fetcher: DocumentFetcher
) -> list[Enriched]:
    if not source.read_linked_documents:
        return [Enriched(c) for c in candidates]
    out: list[Enriched] = []
    for i, c in enumerate(candidates):
        if i >= MAX_DOCUMENTS_PER_RUN:
            out.append(Enriched(c, ("announcement not read: per-run document limit reached",)))
        else:
            out.append(read_deadline_from_document(c, source, fetcher))
    return out
