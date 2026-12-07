import pytest

from opportunity_atlas.net.urls import (
    UnsafeUrlError,
    canonicalize_url,
    host_matches,
    registrable_domain,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "HTTPS://Example.EDU:443/a/b/?utm_source=x&b=2&a=1#frag",
            "https://example.edu/a/b?a=1&b=2",
        ),
        ("http://example.edu:80//jobs//1/", "http://example.edu/jobs/1"),
        ("https://example.edu", "https://example.edu/"),
        ("https://example.edu/x?gclid=1&fbclid=2&ref=home", "https://example.edu/x"),
        ("https://example.edu:8443/x", "https://example.edu:8443/x"),
    ],
)
def test_canonicalize(raw: str, expected: str) -> None:
    assert canonicalize_url(raw) == expected


@pytest.mark.parametrize(
    "bad",
    ["ftp://example.edu/x", "javascript:alert(1)", "https://user:pw@example.edu/", "https:///x"],
)
def test_canonicalize_refuses_unsafe(bad: str) -> None:
    with pytest.raises(UnsafeUrlError):
        canonicalize_url(bad)


def test_registrable_domain() -> None:
    assert registrable_domain("jobs.acme.co.uk") == "acme.co.uk"
    assert registrable_domain("a.b.example.edu") == "example.edu"


def test_host_matches_subdomains_only() -> None:
    assert host_matches("careers.example.edu", ("example.edu",))
    assert not host_matches("evilexample.edu", ("example.edu",))
    assert not host_matches("example.edu.evil.com", ("example.edu",))
