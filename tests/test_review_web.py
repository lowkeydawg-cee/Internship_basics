"""The offline /review page: sections, headers, CSRF, approvals, escaping."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import HttpUrl

from opportunity_atlas.cli import FixtureFetcher, main
from opportunity_atlas.domain.models import Opportunity, ReviewStatus, Source, SourceKind
from opportunity_atlas.pipeline.derive import refresh_derived
from opportunity_atlas.pipeline.discover import run_discovery
from opportunity_atlas.sources import load_registry
from opportunity_atlas.storage.repository import SQLiteRepository
from opportunity_atlas.web.app import create_app

ROOT = Path(__file__).parents[1]
TOKEN = "test-token"
EVIL_FEED = "https://www.atlas-demo-evil.ac.rw/feed.xml"
EVIL_RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item>
  <title>&lt;script&gt;alert(1)&lt;/script&gt; Kigali internship</title>
  <link>javascript:alert(document.cookie)</link>
  <description><![CDATA[<p>Location: Kigali, Rwanda</p>
  <p><img src=x onerror=alert(2)> Deadline: 30 January 2027</p>]]></description>
</item></channel></rss>"""


@pytest.fixture(scope="module")
def db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    path = tmp_path_factory.mktemp("web") / "web.db"
    mp = pytest.MonkeyPatch()
    mp.chdir(ROOT)
    mp.setenv("ATLAS_DATABASE_PATH", str(path))
    mp.setenv("ATLAS_SOURCES_FILE", "config/sources.toml")
    mp.setenv("ATLAS_PROFILE_FILE", str(path.parent / "absent.toml"))
    assert main(["seed-demo"]) == 0
    feed = path.parent / "evil.xml"
    feed.write_text(EVIL_RSS, "utf-8")
    evil = Source(
        id="evil",
        name="evil",
        kind=SourceKind.RSS,
        url=HttpUrl(EVIL_FEED),
        organization="Evil",
        official_domains=("atlas-demo-evil.ac.rw",),
        country="RW",
    )
    repo = SQLiteRepository(path)
    run_discovery(evil, FixtureFetcher({EVIL_FEED: feed}), repo, date(2026, 12, 7))
    sources = load_registry(ROOT / "config/sources.toml") | {"evil": evil}
    refresh_derived(repo, sources, None, date(2026, 12, 7))
    repo.close()
    yield path
    mp.undo()


@pytest.fixture
def client(db: Path) -> TestClient:
    return TestClient(create_app(db, csrf_token=TOKEN, show_demo=True), follow_redirects=False)


def _find(db: Path, title: str, source_id: str | None = None) -> Opportunity:
    repo = SQLiteRepository(db)
    try:
        for o in repo.list_opportunities():
            if title in o.title and (source_id is None or o.source_id == source_id):
                return o
    finally:
        repo.close()
    raise AssertionError(title)


def _ids(html: str) -> list[str]:
    return [i for i in re.findall(r'href="/review/([^"?]+)"', html) if i != "static.css"]


def test_security_headers(client: TestClient) -> None:
    r = client.get("/review")
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp
    assert "script-src" not in csp or "'unsafe-inline'" not in csp
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    # The only script is the same-origin look switch; no inline code.
    assert re.findall(r"<script[^>]*>", r.text.lower()) == ['<script src="/theme.js">']


def test_front_page_and_how_it_works(client: TestClient) -> None:
    home = client.get("/")
    assert home.status_code == 200
    assert "Find it. Check it. Apply yourself." in home.text
    assert 'href="/how-it-works"' in home.text
    assert 'href="/dashboard"' in home.text
    assert re.findall(r"<script[^>]*>", home.text.lower()) == ['<script src="/theme.js">']
    how = client.get("/how-it-works")
    assert how.status_code == 200
    assert "What BackToIt never does." in how.text
    assert 'aria-current="page"' in how.text


def test_default_feed_excludes_general_international(client: TestClient) -> None:
    default = client.get("/review").text
    everything = client.get("/review?scope=all&show=all").text
    assert "Global Graduate Fellowship" not in default
    assert "Global Graduate Fellowship" in everything
    assert len(_ids(everything)) > len(_ids(default))


def test_list_shows_every_state_badge(client: TestClient) -> None:
    html = client.get("/review?scope=all&show=all").text
    for badge in ("verified", "uncertain", "rejected", "expired", "closed"):
        assert f"b-{badge}" in html, badge


def test_detail_has_every_required_section(client: TestClient, db: Path) -> None:
    o = _find(db, "ICT Support Internship 2027", "demo-rw-poly")
    html = client.get(f"/review/{o.id}").text
    for section in (
        "facts",
        "relevance",
        "verification",
        "crosscheck",
        "security",
        "eligibility",
        "score",
        "documents",
        "decision",
    ):
        assert f'id="{section}"' in html, section
    assert "Rwanda-based" in html
    assert "ready for manual" in html.lower()


def test_page_text_is_escaped_and_javascript_link_not_rendered(
    client: TestClient, db: Path
) -> None:
    o = _find(db, "Kigali internship", "evil")
    html = client.get(f"/review/{o.id}").text
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;" in html
    assert "onerror=alert" not in html or "&lt;img" in html
    assert 'href="javascript:' not in html.lower()
    listing = client.get("/review?scope=all&show=all").text
    assert "<script>alert(1)" not in listing


def test_unknown_id_404(client: TestClient) -> None:
    assert client.get("/review/u:doesnotexist").status_code == 404


def _decide(client: TestClient, oid: str, **form: str) -> object:
    data = {"action": "approve", "actor": "Saint", "csrf": TOKEN, "note": "checked"}
    data.update(form)
    return client.post(f"/review/{oid}/decision", data=data)


def test_csrf_token_required(client: TestClient, db: Path) -> None:
    o = _find(db, "Government Digital Fellowship 2027")
    r = _decide(client, o.id, csrf="wrong")
    assert r.status_code == 403  # type: ignore[attr-defined]
    assert _find(db, "Government Digital Fellowship 2027").status is not ReviewStatus.APPROVED


def test_approval_logs_snapshot_hash(client: TestClient, db: Path) -> None:
    o = _find(db, "Government Digital Fellowship 2027")
    r = _decide(client, o.id)
    assert r.status_code == 303  # type: ignore[attr-defined]
    assert _find(db, "Government Digital Fellowship 2027").status is ReviewStatus.APPROVED
    repo = SQLiteRepository(db)
    try:
        log = repo.list_reviews(o.id)
    finally:
        repo.close()
    assert log[-1]["action"] == "approve"
    assert log[-1]["actor"] == "Saint"
    snap = str(log[-1]["snapshot_json"])
    assert hashlib.sha256(snap.encode()).hexdigest() == log[-1]["snapshot_sha256"]
    assert "Government Digital Fellowship 2027" in snap
    page = client.get(f"/review/{o.id}").text
    assert str(log[-1]["snapshot_sha256"])[:12] in page


def test_uncertain_approval_needs_acknowledgement(client: TestClient, db: Path) -> None:
    o = _find(db, "Mechatronics Scholarship 2027", "demo-rw-poly")
    r = _decide(client, o.id)
    assert "error=ack" in r.headers["location"]  # type: ignore[attr-defined]
    assert _find(db, "Mechatronics Scholarship 2027", "demo-rw-poly").status is (
        ReviewStatus.UNCERTAIN
    )
    r = _decide(client, o.id, acknowledge="yes")
    assert r.status_code == 303  # type: ignore[attr-defined]
    assert _find(db, "Mechatronics Scholarship 2027", "demo-rw-poly").status is (
        ReviewStatus.APPROVED
    )


@pytest.mark.parametrize(
    ("title", "source_id"),
    [
        ("Rwanda Youth Internship Programme", None),
        ("Renewable Energy Field Internship", None),
        ("Data Fellowship 2027", None),
    ],
)
def test_rejected_expired_closed_cannot_be_approved(
    client: TestClient, db: Path, title: str, source_id: str | None
) -> None:
    o = _find(db, title, source_id)
    r = _decide(client, o.id, acknowledge="yes")
    assert "error=refused" in r.headers["location"]  # type: ignore[attr-defined]
    assert _find(db, title, source_id).status is not ReviewStatus.APPROVED


def test_unknown_action_rejected(client: TestClient, db: Path) -> None:
    o = _find(db, "Health Research Placement 2027")
    assert _decide(client, o.id, action="submit_application").status_code == 400  # type: ignore[attr-defined]


def test_no_outbound_actions_offered(client: TestClient, db: Path) -> None:
    o = _find(db, "Health Research Placement 2027")
    html = client.get(f"/review/{o.id}").text.lower()
    for word in ("submit application", "send email", "apply now"):
        assert word not in html


def test_bundled_fonts_are_served_locally_and_nothing_else(tmp_path: Path) -> None:
    from opportunity_atlas.web.app import create_app

    client = TestClient(create_app(tmp_path / "f.db"))
    r = client.get("/fonts/IBMPlexMono-Regular.woff2")
    assert r.status_code == 200
    assert r.headers["content-type"] == "font/woff2"
    assert r.content[:4] == b"wOF2"
    assert "font-src 'self'" in r.headers["content-security-policy"]
    for bad in ("OFL-Manrope.txt", "..%2Fapp.py", "missing.woff2"):
        assert client.get(f"/fonts/{bad}").status_code == 404
    css = client.get("/review/static.css").text
    assert "@font-face" in css
    assert "http" not in css  # no font CDN


def test_glass_look_is_default_and_the_switch_is_local_only(tmp_path: Path) -> None:
    from opportunity_atlas.web.app import create_app

    client = TestClient(create_app(tmp_path / "g.db"))
    html = client.get("/").text
    assert '<html lang="en" data-look="glass">' in html
    assert '<script src="/theme.js"></script>' in html
    for mode in ("auto", "light", "dark"):
        assert f'data-mode="{mode}"' in html
    for look in ("glass", "classic"):
        assert f'data-look="{look}" aria-pressed' in html
    js = client.get("/theme.js")
    assert js.status_code == 200
    assert js.headers["content-type"].startswith("text/javascript")
    # Choices stay in this browser: no network calls, no eval, no inline HTML.
    for bad in ("fetch(", "XMLHttpRequest", "eval(", "innerHTML", "http"):
        assert bad not in js.text
    css = client.get("/review/static.css").text
    assert 'html[data-look="glass"]' in css
    assert ':root[data-mode="dark"]' in css
