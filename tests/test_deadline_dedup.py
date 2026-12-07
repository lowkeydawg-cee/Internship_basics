from datetime import date

import pytest
from conftest import RSS_URL, read

from opportunity_atlas.adapters.rss import parse_feed
from opportunity_atlas.domain.models import Source
from opportunity_atlas.normalize.deadline import is_expired, normalize_deadline
from opportunity_atlas.normalize.dedup import fingerprint


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("15 February 2027", date(2027, 2, 15)),
        ("2027-01-31", date(2027, 1, 31)),
        ("February 15, 2027", date(2027, 2, 15)),
        ("25/03/2027", date(2027, 3, 25)),
        ("03/25/2027", date(2027, 3, 25)),
    ],
)
def test_deadline_parses(text: str, expected: date) -> None:
    r = normalize_deadline(text)
    assert r.value == expected
    assert r.uncertainty is None


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("03/04/2027", "ambiguous"),
        ("March 15", "no year"),
        ("rolling basis", "rolling"),
        ("sometime soon 2027-99-99", "unparseable"),
        (None, "not stated"),
        ("", "not stated"),
    ],
)
def test_deadline_uncertain(text: str | None, reason: str) -> None:
    r = normalize_deadline(text)
    assert r.value is None
    assert r.uncertainty is not None
    assert reason in r.uncertainty


def test_is_expired() -> None:
    assert is_expired(date(2026, 1, 1), date(2026, 12, 7))
    assert not is_expired(date(2026, 12, 7), date(2026, 12, 7))
    assert not is_expired(None, date(2026, 12, 7))


def test_tracking_param_duplicate_has_same_fingerprint(rss_source: Source) -> None:
    items = parse_feed(rss_source, read("rss/example_univ_feed.xml"), RSS_URL)
    assert fingerprint(items[0]) == fingerprint(items[1])
    assert len({fingerprint(i) for i in items}) == 6


def test_fingerprint_without_url_falls_back_to_title(rss_source: Source) -> None:
    last = parse_feed(rss_source, read("rss/example_univ_feed.xml"), RSS_URL)[-1]
    assert fingerprint(last).startswith("t:")
