"""Minimal reversible migration runner (SQLite DB-API). Each version has .up.sql and .down.sql."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from importlib import resources

PKG = "opportunity_atlas.storage.migrations"


def _available() -> list[str]:
    names = [p.name for p in resources.files(PKG).iterdir() if p.name.endswith(".up.sql")]
    return sorted(n.removesuffix(".up.sql") for n in names)


def _read(version: str, direction: str) -> str:
    return resources.files(PKG).joinpath(f"{version}.{direction}.sql").read_text("utf-8")


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT)"
    )


# Versions renumbered after they had already run on someone's database: when two
# branches were merged, "0006_app_state" took number 6 and the alert migrations moved up.
# A database that ran them under the old names gets its records renamed, not re-run.
RENAMED = {
    "0006_alerts": "0007_alerts",
    "0007_phone_alerts": "0008_phone_alerts",
}


def _apply_renames(conn: sqlite3.Connection) -> None:
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    with conn:
        for old, new in RENAMED.items():
            if old in done and new not in done:
                conn.execute("UPDATE schema_migrations SET version=? WHERE version=?", (new, old))


def applied(conn: sqlite3.Connection) -> list[str]:
    _ensure_table(conn)
    return [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]


def upgrade(conn: sqlite3.Connection) -> list[str]:
    _ensure_table(conn)
    _apply_renames(conn)
    done = set(applied(conn))
    ran: list[str] = []
    for v in _available():
        if v in done:
            continue
        with conn:
            conn.executescript("BEGIN;" + _read(v, "up") + ";")
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (v, datetime.now(UTC).isoformat()),
            )
        ran.append(v)
    return ran


def downgrade(conn: sqlite3.Connection, steps: int = 1) -> list[str]:
    ran: list[str] = []
    for v in list(reversed(applied(conn)))[:steps]:
        with conn:
            conn.executescript("BEGIN;" + _read(v, "down") + ";")
            conn.execute("DELETE FROM schema_migrations WHERE version = ?", (v,))
        ran.append(v)
    return ran
