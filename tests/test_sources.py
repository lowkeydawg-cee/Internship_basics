from pathlib import Path

import pytest

from opportunity_atlas.sources import RegistryError, load_registry

ROOT = Path(__file__).parents[1]


def test_shipped_registry_loads() -> None:
    reg = load_registry(ROOT / "config/sources.toml")
    assert {"demo-rw-poly", "demo-rw-minict", "demo-intl-scholars", "demo-lead-aggregator"} <= set(
        reg
    )
    for src in reg.values():
        if src.role.value == "authoritative":
            assert src.organization_identity
            assert src.rwanda_relevance_evidence
            assert src.last_manual_verification is not None


def test_legacy_registry_loads_non_strict() -> None:
    reg = load_registry(ROOT / "tests/fixtures/legacy_sources.toml", strict=False)
    assert {"demo-univ-rss", "demo-acme-careers"} <= set(reg)


def test_source_off_its_official_domain_rejected(tmp_path: Path) -> None:
    p = tmp_path / "s.toml"
    p.write_text(
        '[[source]]\nid="x"\nname="x"\nkind="rss"\nurl="https://evil.com/f"\n'
        'organization="X"\nofficial_domains=["x.edu"]\n'
    )
    with pytest.raises(RegistryError):
        load_registry(p)


def test_duplicate_ids_rejected(tmp_path: Path) -> None:
    one = (
        '[[source]]\nid="x"\nname="x"\nkind="rss"\nurl="https://x.edu/f"\n'
        'organization="X"\nofficial_domains=["x.edu"]\n'
    )
    p = tmp_path / "s.toml"
    p.write_text(one + one)
    with pytest.raises(RegistryError):
        load_registry(p)


RW = (
    '[[source]]\nid="x"\nname="x"\nkind="rss"\nurl="https://www.x.ac.rw/feed/a.xml"\n'
    'organization="X"\nofficial_domains=["x.ac.rw"]\n'
)
PROVENANCE = (
    'organization_identity="X"\nrwanda_relevance_evidence="Kigali"\n'
    "last_manual_verification=2026-11-01\n"
)


def test_strict_registry_requires_provenance(tmp_path: Path) -> None:
    p = tmp_path / "s.toml"
    p.write_text(RW)
    with pytest.raises(RegistryError, match="organization_identity"):
        load_registry(p)
    p.write_text(RW + PROVENANCE)
    assert load_registry(p)["x"].last_manual_verification is not None


def test_discovery_lead_needs_no_provenance(tmp_path: Path) -> None:
    p = tmp_path / "s.toml"
    p.write_text(RW + 'role="discovery_lead"\n')
    assert load_registry(p)["x"].role.value == "discovery_lead"


def test_source_url_must_be_inside_allowed_paths(tmp_path: Path) -> None:
    p = tmp_path / "s.toml"
    p.write_text(RW + PROVENANCE + 'allowed_paths=["/careers"]\n')
    with pytest.raises(RegistryError, match="allowed_paths"):
        load_registry(p)


def test_cross_check_with_unknown_source_rejected(tmp_path: Path) -> None:
    p = tmp_path / "s.toml"
    p.write_text(RW + PROVENANCE + 'cross_check_with=["ghost"]\n')
    with pytest.raises(RegistryError, match="ghost"):
        load_registry(p)
