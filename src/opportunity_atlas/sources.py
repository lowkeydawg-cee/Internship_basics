"""Curated source registry, loaded from TOML. Only listed sources are ever crawled."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import HttpUrl

from opportunity_atlas.domain.models import ATS_KINDS, Source, SourceKind
from opportunity_atlas.net.urls import host_matches, hostname

ATS_API_HOSTS = {
    SourceKind.GREENHOUSE: "boards-api.greenhouse.io",
    SourceKind.LEVER: "lever.co",  # api.lever.co and api.eu.lever.co
}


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
            title_pattern=raw.get("title_pattern"),
            board_verified=bool(raw.get("board_verified", False)),
            board_verified_evidence=raw.get("board_verified_evidence"),
        )
        if src.id in sources:
            raise RegistryError(f"duplicate source id {src.id!r}")
        host = hostname(str(src.url))
        if src.kind in ATS_KINDS:
            if not host_matches(host, (ATS_API_HOSTS[src.kind],)):
                raise RegistryError(
                    f"source {src.id!r} must use the {ATS_API_HOSTS[src.kind]} API host"
                )
        elif not host_matches(host, src.official_domains):
            raise RegistryError(f"source {src.id!r} url is not on one of its official_domains")
        sources[src.id] = src
    return sources
