from pathlib import Path

import pytest

from opportunity_atlas.sources import RegistryError, load_registry

ROOT = Path(__file__).parents[1]


def test_shipped_registry_loads() -> None:
    reg = load_registry(ROOT / "config/sources.toml")
    assert set(reg) == {"demo-univ-rss", "demo-acme-careers"}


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
