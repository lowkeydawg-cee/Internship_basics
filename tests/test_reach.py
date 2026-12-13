"""Reaching more official sources: text recognition for scans, a guarded browser reader."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from opportunity_atlas.adapters import ocr
from opportunity_atlas.adapters.ocr import ocr_available, ocr_pdf
from opportunity_atlas.domain.models import Source, SourceKind
from opportunity_atlas.net.browser import BrowserFetcher, allowed_request
from opportunity_atlas.net.http import FetchResult
from opportunity_atlas.normalize.deadline_mentions import find_deadlines
from opportunity_atlas.sources import load_registry

ROOT = Path(__file__).parents[1]
REAL = ROOT / "demo/real"


def _fake_runner(text: bytes) -> ocr.Runner:
    def run(cmd: list[str]) -> subprocess.CompletedProcess[bytes]:
        if cmd[0].endswith("pdftoppm"):
            Path(cmd[-1] + "-1.png").write_bytes(b"png")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if "--list-langs" in cmd:
            return subprocess.CompletedProcess(cmd, 0, b"List of languages:\neng\n", b"")
        assert cmd[2] == "stdout"  # writes nothing to disk but our temp folder
        return subprocess.CompletedProcess(cmd, 0, text, b"")

    return run


def test_ocr_reads_a_scan_with_fixed_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "opportunity_atlas.adapters.ocr.shutil.which", lambda name: f"/usr/bin/{name}"
    )
    got = ocr_pdf(b"%PDF-1.4 scan", runner=_fake_runner(b"Application deadline: 30 September 2026"))
    assert got.error is None
    assert got.pages == 1
    assert find_deadlines(got.text).raw == "30 September 2026"


def test_ocr_missing_tools_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("opportunity_atlas.adapters.ocr.shutil.which", lambda name: None)
    got = ocr_pdf(b"%PDF-1.4")
    assert got.text is None
    assert got.error is not None
    assert "tesseract-ocr" in got.error


def test_ocr_timeout_is_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "opportunity_atlas.adapters.ocr.shutil.which", lambda name: f"/usr/bin/{name}"
    )

    def slow(cmd: list[str]) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(cmd, 60)

    got = ocr_pdf(b"%PDF-1.4", runner=slow)
    assert got.error is not None
    assert "too long" in got.error


@pytest.mark.skipif(not ocr_available(), reason="poppler-utils and tesseract-ocr not installed")
def test_real_scanned_hec_pdf_is_read_by_text_recognition() -> None:
    got = ocr_pdf((REAL / "hec_jica.pdf").read_bytes())
    assert got.text is not None
    assert "JICA" in got.text


# --- browser reader ---------------------------------------------------------------

OFFICIAL = ("internship.rw",)


@pytest.mark.parametrize(
    ("url", "kind", "ok"),
    [
        ("https://internship.rw/app.js", "script", True),
        ("https://api.internship.rw/listings", "xhr", True),
        ("https://internship.rw/logo.png", "image", False),  # images are skipped
        ("http://internship.rw/data", "xhr", False),  # HTTPS only
        ("https://tracker.example.com/pixel", "script", False),  # third parties blocked
        ("https://internship.rw.evil.example/x", "xhr", False),
        ("https://169.254.169.254/latest", "xhr", False),
    ],
)
def test_browser_only_reaches_official_hosts(url: str, kind: str, ok: bool) -> None:
    assert allowed_request(url, kind, OFFICIAL) is ok


SRC = Source(
    id="rw-internship-portal",
    name="Internship portal",
    kind=SourceKind.HTML,
    url="https://internship.rw/",
    organization="RDB",
    official_domains=OFFICIAL,
    render=True,
    render_hosts=("api.example.org",),
)


class Polite:
    def __init__(self, content_type: str) -> None:
        self.content_type = content_type
        self.calls: list[str] = []

    def get(self, url: str, min_interval: float = 10, max_bytes: int = 1) -> FetchResult:
        self.calls.append(url)
        return FetchResult(url, url + "#final", 200, "<html>empty shell</html>", self.content_type)


def test_browser_fetcher_checks_politely_first_then_renders() -> None:
    seen: list[tuple[str, tuple[str, ...]]] = []

    def render(url: str, allowed: tuple[str, ...], ua: str) -> str:
        seen.append((url, allowed))
        return "<html><div class=job>Intern</div></html>"

    polite = Polite("text/html; charset=utf-8")
    got = BrowserFetcher(polite, SRC, "BackToItBot", render=render).get("https://internship.rw/")
    assert polite.calls == ["https://internship.rw/"]  # robots, SSRF, rate limit applied
    assert seen == [("https://internship.rw/#final", ("internship.rw", "api.example.org"))]
    assert "Intern" in got.text


def test_browser_fetcher_leaves_documents_alone() -> None:
    def render(url: str, allowed: tuple[str, ...], ua: str) -> str:
        raise AssertionError("PDFs are not rendered")

    pdf = BrowserFetcher(Polite("application/pdf"), SRC, "ua", render=render).get("https://x")
    assert pdf.status == 200


def test_registry_reads_render_settings(tmp_path: Path) -> None:
    reg = tmp_path / "s.toml"
    reg.write_text(
        '[[source]]\nid = "x"\nname = "X"\nkind = "html"\nurl = "https://internship.rw/"\n'
        'organization = "RDB"\nofficial_domains = ["internship.rw"]\nrender = true\n'
        'render_hosts = ["api.internship.rw"]\n'
    )
    s = load_registry(reg, strict=False)["x"]
    assert s.render
    assert s.render_hosts == ("api.internship.rw",)
