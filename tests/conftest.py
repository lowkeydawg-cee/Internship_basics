from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from pydantic import HttpUrl

from opportunity_atlas.domain.models import Source, SourceKind
from opportunity_atlas.storage.repository import SQLiteRepository

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 7)
RSS_URL = "https://scholarships.example.edu/feed.xml"
HTML_URL = "https://careers.acme-robotics.example.org/internships"


@pytest.fixture
def rss_source() -> Source:
    return Source(
        id="rss",
        name="Feed",
        kind=SourceKind.RSS,
        url=HttpUrl(RSS_URL),
        organization="Example University",
        official_domains=("example.edu",),
    )


@pytest.fixture
def html_source() -> Source:
    return Source(
        id="html",
        name="Acme",
        kind=SourceKind.HTML,
        url=HttpUrl(HTML_URL),
        organization="Acme Robotics",
        official_domains=("acme-robotics.example.org",),
        list_selector="article.job",
    )


@pytest.fixture
def repo() -> Iterator[SQLiteRepository]:
    r = SQLiteRepository(":memory:")
    yield r
    r.close()


def read(rel: str) -> str:
    return (FIXTURES / rel).read_text("utf-8")
