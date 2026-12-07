"""Runtime settings, read from environment variables only. See docs/configuration.md."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MODEL = "claude-opus-5-5"


@dataclass(frozen=True)
class Settings:
    database_path: Path = Path("var/atlas.db")
    sources_file: Path = Path("config/sources.toml")
    profile_file: Path = Path("config/profile.toml")  # optional; gitignored (personal data)
    user_agent: str = "OpportunityAtlasBot/0.1 (+https://github.com/; contact via repo issues)"
    http_timeout_seconds: float = 15.0
    http_max_attempts: int = 3
    claude_model: str = DEFAULT_MODEL
    # Never logged or repr'd.
    anthropic_api_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = dict(os.environ) if env is None else env
        return cls(
            database_path=Path(e.get("ATLAS_DATABASE_PATH", "var/atlas.db")),
            sources_file=Path(e.get("ATLAS_SOURCES_FILE", "config/sources.toml")),
            profile_file=Path(e.get("ATLAS_PROFILE_FILE", "config/profile.toml")),
            user_agent=e.get("ATLAS_USER_AGENT", cls.user_agent),
            http_timeout_seconds=float(e.get("ATLAS_HTTP_TIMEOUT_SECONDS", "15")),
            http_max_attempts=max(1, min(5, int(e.get("ATLAS_HTTP_MAX_ATTEMPTS", "3")))),
            claude_model=e.get("CLAUDE_MODEL") or DEFAULT_MODEL,
            anthropic_api_key=e.get("ANTHROPIC_API_KEY") or None,
        )
