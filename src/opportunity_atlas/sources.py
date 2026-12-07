"""Curated source registry, loaded from TOML. Only listed sources are ever crawled."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import HttpUrl

from opportunity_atlas.domain.models import Source, SourceKind
from opportunity_atlas.net.urls import host_matches, hostname


class RegistryError(ValueError):
    pass


def load_registry(path: Path) -> dict[str, Source]:
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    sources: dict[str, Source] = {}
    for raw in data.get("source", []):
        src = Source(
            id=raw["id"],
            name=raw["name"],
            kind=SourceKind(raw["kind"]),
            url=HttpUrl(raw["url"]),
            organization=raw["organization"],
            official_domains=tuple(raw["official_domains"]),
            min_interval_seconds=float(raw.get("min_interval_seconds", 10.0)),
            enabled=bool(raw.get("enabled", True)),
            list_selector=raw.get("list_selector"),
        )
        if src.id in sources:
            raise RegistryError(f"duplicate source id {src.id!r}")
        if not host_matches(hostname(str(src.url)), src.official_domains):
            raise RegistryError(f"source {src.id!r} url is not on one of its official_domains")
        sources[src.id] = src
    return sources
