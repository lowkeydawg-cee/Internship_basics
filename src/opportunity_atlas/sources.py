"""Curated source registry, loaded from TOML. Only listed sources are ever crawled."""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path

from pydantic import HttpUrl

from opportunity_atlas.domain.models import ATS_KINDS, Source, SourceKind, SourceRole
from opportunity_atlas.matching.rwanda import RwandaRelevance
from opportunity_atlas.net.urls import host_matches, hostname, path_allowed

RELEVANCE_VALUES = frozenset(c.value for c in RwandaRelevance)

ATS_API_HOSTS = {
    SourceKind.GREENHOUSE: "boards-api.greenhouse.io",
    SourceKind.LEVER: "lever.co",  # api.lever.co and api.eu.lever.co
}


class RegistryError(ValueError):
    pass


DEMO_PREFIX = "demo-"


def is_demo(source_id: str) -> bool:
    """True for the fictional demo sources (kept out of the real feed by default)."""
    return source_id.startswith(DEMO_PREFIX)


def load_registry(path: Path, strict: bool = True) -> dict[str, Source]:
    """Load and validate the registry. ``strict`` requires full provenance on
    authoritative sources (organization identity, Rwanda evidence, verification date)."""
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
            role=SourceRole(raw.get("role", "authoritative")),
            organization_identity=raw.get("organization_identity"),
            country=raw.get("country"),
            rwanda_relevance_evidence=raw.get("rwanda_relevance_evidence"),
            allowed_paths=tuple(raw.get("allowed_paths", ())),
            last_manual_verification=_date(raw.get("last_manual_verification")),
            cross_check_with=tuple(raw.get("cross_check_with", ())),
            organization_selector=raw.get("organization_selector"),
            relevance_hint=raw.get("relevance_hint"),
            read_linked_documents=bool(raw.get("read_linked_documents", False)),
            empty_state_marker=raw.get("empty_state_marker"),
            allow_empty=bool(raw.get("allow_empty", False)),
            render=bool(raw.get("render", False)),
            render_hosts=tuple(raw.get("render_hosts", ())),
        )
        if src.relevance_hint is not None and src.relevance_hint not in RELEVANCE_VALUES:
            raise RegistryError(
                f"source {src.id!r} relevance_hint must be one of {sorted(RELEVANCE_VALUES)}"
            )
        if src.relevance_hint is not None and not src.rwanda_relevance_evidence:
            raise RegistryError(f"source {src.id!r} relevance_hint needs rwanda_relevance_evidence")
        if src.id in sources:
            raise RegistryError(f"duplicate source id {src.id!r}")
        host = hostname(str(src.url))
        # Fictional atlas-demo-* domains must carry a demo id, so the app can always
        # keep them out of the real feed.
        if "atlas-demo" in host and not is_demo(src.id):
            raise RegistryError(
                f"source {src.id!r} is on a fictional atlas-demo-* domain; its id must start "
                f"with {DEMO_PREFIX!r}"
            )
        if src.kind in ATS_KINDS:
            if not host_matches(host, (ATS_API_HOSTS[src.kind],)):
                raise RegistryError(
                    f"source {src.id!r} must use the {ATS_API_HOSTS[src.kind]} API host"
                )
        elif not host_matches(host, src.official_domains):
            raise RegistryError(f"source {src.id!r} url is not on one of its official_domains")
        if not path_allowed(str(src.url), src.allowed_paths):
            raise RegistryError(f"source {src.id!r} url is outside its allowed_paths")
        if src.role is SourceRole.AUTHORITATIVE and strict:
            missing = [
                name
                for name in (
                    "organization_identity",
                    "rwanda_relevance_evidence",
                    "last_manual_verification",
                )
                if getattr(src, name) in (None, "")
            ]
            if missing:
                raise RegistryError(f"authoritative source {src.id!r} is missing {missing}")
        sources[src.id] = src
    for src in sources.values():
        unknown = [x for x in src.cross_check_with if x not in sources]
        if unknown:
            raise RegistryError(f"source {src.id!r} cross-checks unknown sources {unknown}")
    return sources


def _date(v: object) -> date | None:
    if v is None or isinstance(v, date):
        return v
    return date.fromisoformat(str(v))
