"""Untrusted documents: safe text extraction, deadline reading, PDF enrichment."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path

import pytest
from pydantic import HttpUrl
from pypdf import PdfWriter

from opportunity_atlas.cli import FixtureFetcher
from opportunity_atlas.documents.deadline_reader import find_document_deadline
from opportunity_atlas.documents.textract import (
    MAX_BYTES,
    MAX_DOCX_XML_BYTES,
    ExtractionError,
    extract_text,
    sniff,
)
from opportunity_atlas.domain.models import ReviewStatus, Source
from opportunity_atlas.net.http import FetchResult
from opportunity_atlas.pipeline.discover import run_discovery
from opportunity_atlas.pipeline.enrich import enrich_document_deadlines
from opportunity_atlas.sources import load_registry
from opportunity_atlas.storage.repository import SQLiteRepository

ROOT = Path(__file__).parents[1]
REAL = ROOT / "demo/real"
PDF = REAL / "hec_commonwealth_2026.pdf"
PDF_URL = "https://www.hec.gov.rw/fileadmin/user_upload/HEC/Scholarships/2026_COMMONWEALTH_SCHOLARSHIPS.pdf"
AS_OF = date(2026, 12, 7)
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx(xml: str | bytes, name: str = "word/document.xml") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(name, xml)
    return buf.getvalue()


def _para(*texts: str) -> str:
    body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in texts)
    return f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>'


# --- textract ---------------------------------------------------------------------------


def test_sniff_uses_content_not_name() -> None:
    assert sniff(b"%PDF-1.7 ...") == "pdf"
    assert sniff(b"PK\x03\x04rest") == "docx"
    assert sniff(b"plain words") == "text"
    assert sniff(b"\x7fELF\x00\x00\x01") == "unknown"
    assert sniff(b"MZ\x90\x00\x03\x00") == "unknown"


def test_real_pdf_text_is_extracted() -> None:
    out = extract_text(PDF.read_bytes())
    assert out.kind == "pdf"
    assert out.pages
    assert out.pages >= 1
    assert "Commonwealth" in out.text


def test_docx_paragraphs_are_read() -> None:
    out = extract_text(_docx(_para("Jean Uwase", "Nationality: Rwandan")))
    assert out.kind == "docx"
    assert out.text.splitlines() == ["Jean Uwase", "Nationality: Rwandan"]


def test_executables_and_binary_are_refused() -> None:
    with pytest.raises(ExtractionError, match="only PDF"):
        extract_text(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64)


def test_oversized_file_is_refused() -> None:
    with pytest.raises(ExtractionError, match="larger than"):
        extract_text(b"a" * (MAX_BYTES + 1))


def test_encrypted_pdf_is_refused() -> None:
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.encrypt("secret")
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(ExtractionError, match="encrypted"):
        extract_text(buf.getvalue())


def test_broken_pdf_is_refused_not_crashed() -> None:
    with pytest.raises(ExtractionError):
        extract_text(b"%PDF-1.7\n" + b"garbage " * 200)


def test_zip_bomb_docx_is_refused() -> None:
    bomb = _docx(b"<w:document/>" + b" " * (MAX_DOCX_XML_BYTES + 10))
    assert len(bomb) < 200_000  # tiny on disk, huge when unpacked
    with pytest.raises(ExtractionError, match="zip bomb"):
        extract_text(bomb)


def test_docx_with_entities_is_refused() -> None:
    xml = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaaaaaaaa">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p>'
        "</w:body></w:document>"
    )
    with pytest.raises(ExtractionError, match="unsafe"):
        extract_text(_docx(xml))


def test_docx_with_external_entity_is_refused() -> None:
    xml = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>&x;</w:t></w:r></w:p>'
        "</w:body></w:document>"
    )
    with pytest.raises(ExtractionError):
        extract_text(_docx(xml))


def test_zip_without_word_document_is_refused() -> None:
    with pytest.raises(ExtractionError, match="not a Word"):
        extract_text(_docx("hello", name="payload.sh"))


def test_invisible_direction_characters_are_stripped() -> None:
    out = extract_text("Dead​line: 1 May 2027 ‮evil".encode())
    assert "​" not in out.text
    assert "‮" not in out.text
    assert "Deadline: 1 May 2027" in out.text


# --- deadline reader --------------------------------------------------------------------


def test_deadline_on_cue_line() -> None:
    d = find_document_deadline("Intro\nThe deadline for applications is 15 March 2027.\nEnd")
    assert d.value == "15 March 2027"
    assert d.quote
    assert "deadline" in d.quote.lower()
    assert d.note == ""


def test_deadline_in_table_layout_next_line() -> None:
    d = find_document_deadline("Opening date\n1 January 2027\nClosing date\n28 February 2027")
    assert d.value == "28 February 2027"


def test_dates_without_a_cue_are_ignored() -> None:
    d = find_document_deadline("Published on 3 October 2026.\nAwards start in September 2027.")
    assert d.value is None
    assert d.quote is None


def test_contradictory_dates_use_earliest_and_say_so() -> None:
    d = find_document_deadline(
        "Applications close on or before 30 April 2027.\nDeadline: 15 April 2027"
    )
    assert d.value == "15 April 2027"
    assert set(d.candidates) == {"2027-04-30", "2027-04-15"}
    assert "several" in d.note.lower() or "differ" in d.note.lower()


def test_real_hec_pdf_deadline() -> None:
    d = find_document_deadline(extract_text(PDF.read_bytes()).text)
    assert d.value == "20 October 2026"
    assert d.quote


# --- enrichment -------------------------------------------------------------------------


@pytest.fixture
def hec() -> tuple[SQLiteRepository, dict[str, Source]]:
    registry = load_registry(ROOT / "config/sources.toml")
    src = registry["rw-hec-scholarships"]
    repo = SQLiteRepository(":memory:")
    domains = tuple(sorted({d for s in registry.values() for d in s.official_domains}))
    fetcher = FixtureFetcher({str(src.url): REAL / "hec_scholarships.html"})
    run_discovery(src, fetcher, repo, AS_OF, registry_domains=domains)
    return repo, registry


def _commonwealth(repo: SQLiteRepository):  # type: ignore[no-untyped-def]
    return next(o for o in repo.list_opportunities() if o.candidate.apply_url.value == PDF_URL)


def test_pdf_deadline_is_read_with_evidence(
    hec: tuple[SQLiteRepository, dict[str, Source]],
) -> None:
    repo, registry = hec
    assert _commonwealth(repo).deadline is None
    stats = enrich_document_deadlines(repo, registry, FixtureFetcher({PDF_URL: PDF}), AS_OF)
    assert stats.deadlines_found == 1
    o = _commonwealth(repo)
    assert o.deadline == date(2026, 10, 20)
    assert o.status is ReviewStatus.EXPIRED
    ev = o.candidate.deadline_text.evidence
    assert ev is not None
    assert str(ev.source_url) == PDF_URL
    assert ev.quote
    assert "deadline not stated" not in o.uncertainties
    # The other announcements have no saved PDF: counted as failed, left untouched.
    assert stats.failed >= 1
    others = [x for x in repo.list_opportunities() if x.id != o.id]
    assert all(x.deadline is None for x in others)


def test_enrichment_is_idempotent(hec: tuple[SQLiteRepository, dict[str, Source]]) -> None:
    repo, registry = hec
    fetcher = FixtureFetcher({PDF_URL: PDF})
    enrich_document_deadlines(repo, registry, fetcher, AS_OF)
    again = enrich_document_deadlines(repo, registry, fetcher, AS_OF)
    assert again.deadlines_found == 0  # already has a deadline, not re-read


class _Redirecting:
    """Serves the real PDF but reports a final URL somewhere else."""

    def __init__(self, final: str) -> None:
        self.final = final
        self.calls: list[str] = []

    def get(self, url: str, min_interval: float = 0) -> FetchResult:
        self.calls.append(url)
        return FetchResult(
            requested_url=url,
            final_url=self.final,
            status=200,
            content_type="application/pdf",
            text="",
            content=PDF.read_bytes(),
        )


def test_redirect_off_official_site_is_refused(
    hec: tuple[SQLiteRepository, dict[str, Source]],
) -> None:
    repo, registry = hec
    fetcher = _Redirecting("https://hec-gov-rw.example.com/2026.pdf")
    stats = enrich_document_deadlines(repo, registry, fetcher, AS_OF)
    assert stats.deadlines_found == 0
    assert stats.failed >= 1
    assert _commonwealth(repo).deadline is None


def test_redirect_outside_allowed_paths_is_refused(
    hec: tuple[SQLiteRepository, dict[str, Source]],
) -> None:
    repo, registry = hec
    fetcher = _Redirecting("https://www.hec.gov.rw/admin/private.pdf")
    stats = enrich_document_deadlines(repo, registry, fetcher, AS_OF)
    assert stats.deadlines_found == 0
    assert _commonwealth(repo).deadline is None


def test_off_domain_pdf_links_are_never_fetched(
    hec: tuple[SQLiteRepository, dict[str, Source]],
) -> None:
    repo, registry = hec
    o = _commonwealth(repo)
    evil = o.candidate.model_copy(
        update={
            "apply_url": o.candidate.apply_url.model_copy(
                update={"value": "https://evil.example.com/Scholarships/x.pdf"}
            )
        }
    )
    repo.update_from_document(
        o.id,
        candidate_json=evil.model_dump_json(),
        deadline=None,
        status=o.status,
        uncertainties=o.uncertainties,
    )
    fetcher = _Redirecting(PDF_URL)
    enrich_document_deadlines(repo, registry, fetcher, AS_OF)
    assert "https://evil.example.com/Scholarships/x.pdf" not in fetcher.calls
    assert all(HttpUrl(u).host == "www.hec.gov.rw" for u in fetcher.calls)
