import pytest
from conftest import HTML_URL, RSS_URL, read

from opportunity_atlas.adapters.common import find_labeled, html_to_text
from opportunity_atlas.adapters.html_careers import parse_career_page
from opportunity_atlas.adapters.rss import FeedParseError, parse_feed
from opportunity_atlas.domain.models import OpportunityKind, Source


def test_rss_official_listing_has_evidence(rss_source: Source) -> None:
    items = parse_feed(rss_source, read("rss/example_univ_feed.xml"), RSS_URL)
    assert len(items) == 7
    first = items[0]
    assert first.title.value is not None
    assert first.title.value.startswith("Undergraduate Research")
    assert first.title.evidence.selector == "item[1]/title"
    assert first.deadline_text.value == "15 February 2027"
    assert first.deadline_text.evidence.quote == "Application deadline: 15 February 2027"
    assert first.location.value == "Boston, MA"
    assert first.organization.value == "Example University"
    assert first.kind is OpportunityKind.INTERNSHIP
    assert str(first.apply_url.evidence.source_url) == RSS_URL


def test_rss_missing_fields_marked_missing(rss_source: Source) -> None:
    last = parse_feed(rss_source, read("rss/example_univ_feed.xml"), RSS_URL)[-1]
    assert last.apply_url.value is None
    assert last.apply_url.evidence.missing
    assert last.deadline_text.value is None
    assert last.deadline_text.evidence.missing


def test_rss_malformed_raises(rss_source: Source) -> None:
    with pytest.raises(FeedParseError):
        parse_feed(rss_source, read("rss/malformed.xml"), RSS_URL)


def test_rss_xxe_refused(rss_source: Source) -> None:
    with pytest.raises(FeedParseError):
        parse_feed(rss_source, read("rss/xxe.xml"), RSS_URL)


def test_atom_feed(rss_source: Source) -> None:
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><title>Example University</title>
      <entry><title>Summer Scholarship</title><link href="https://example.edu/s"/>
      <summary>Deadline: 1 May 2027</summary></entry></feed>"""
    [c] = parse_feed(rss_source, atom, RSS_URL)
    assert c.apply_url.value == "https://example.edu/s"
    assert c.deadline_text.value == "1 May 2027"
    assert c.kind is OpportunityKind.SCHOLARSHIP


def test_html_listings_and_selectors(html_source: Source) -> None:
    items = parse_career_page(html_source, read("html/acme_careers.html"), HTML_URL)
    assert len(items) == 4
    a = items[0]
    assert a.title.value == "Robotics Software Intern (Summer 2027)"
    assert a.apply_url.value == (
        "https://careers.acme-robotics.example.org/internships/robotics-software-2027?ref=homepage"
    )
    assert a.deadline_text.value == "2027-01-31"
    assert a.location.value == "Pittsburgh, PA (hybrid)"
    assert a.organization.value == "Acme Robotics"
    assert a.title.evidence.selector is not None


def test_html_scripts_are_not_extracted(html_source: Source) -> None:
    items = parse_career_page(html_source, read("html/acme_careers.html"), HTML_URL)
    assert all("applyTracking" not in (i.description.value or "") for i in items)


def test_html_without_org_meta_marks_missing(html_source: Source) -> None:
    [c] = parse_career_page(
        html_source, "<article class='job'><h2>X Intern</h2></article>", HTML_URL
    )
    assert c.organization.value is None
    assert c.organization.evidence.missing
    assert c.apply_url.evidence.missing


def test_html_to_text_strips_zero_width_and_scripts() -> None:
    assert html_to_text("<p>a\u200bb</p><script>evil()</script>") == "ab"


def test_find_labeled_none_when_absent() -> None:
    assert find_labeled("nothing here", "deadline") is None


def test_bidi_controls_stripped() -> None:
    assert html_to_text("<p>pay‮ eef</p>") == "pay eef"
