"""Repository interface and the SQLite implementation.

PostgreSQL/Supabase gets its own implementation of the same Protocol; the SQL in the
migrations is written to run on both.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Protocol

from opportunity_atlas.applications import STATUSES, Application, MailFindingRow
from opportunity_atlas.domain.models import (
    CrawlRun,
    CrawlRunStatus,
    ListingCandidate,
    Opportunity,
    PolicyDecision,
    ReviewStatus,
    SourceHealth,
    SourceHealthState,
)
from opportunity_atlas.storage import migrate

# Order of the preview's health table: the sources that most need a look come first.
_HEALTH_RANK = {
    SourceHealthState.PARSER_BROKEN: 0,
    SourceHealthState.FAILED: 1,
    SourceHealthState.BLOCKED: 2,
    SourceHealthState.DEGRADED: 3,
    SourceHealthState.HEALTHY: 4,
}


class Repository(Protocol):
    def start_run(self, source_id: str) -> CrawlRun: ...
    def finish_run(self, run: CrawlRun) -> None: ...
    def upsert_opportunity(self, opp: Opportunity) -> bool: ...
    def get_by_fingerprint(self, fingerprint: str) -> Opportunity | None: ...
    def list_opportunities(
        self, status: ReviewStatus | None = None, include_closed: bool = True
    ) -> list[Opportunity]: ...
    def record_review(
        self,
        opportunity_id: str,
        action: str,
        actor: str,
        note: str | None,
        snapshot_json: str | None = None,
    ) -> str | None: ...
    def mark_unseen(self, source_id: str, run_id: str, threshold: int) -> int: ...
    def record_health(self, health: SourceHealth) -> bool: ...
    def last_healthy(self, source_id: str) -> SourceHealth | None: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


class SQLiteRepository:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        migrate.upgrade(self.conn)

    def close(self) -> None:
        self.conn.close()

    # crawl runs -----------------------------------------------------------
    def start_run(self, source_id: str) -> CrawlRun:
        run = CrawlRun(id=str(uuid.uuid4()), source_id=source_id, started_at=datetime.now(UTC))
        with self.conn:
            self.conn.execute(
                "INSERT INTO crawl_runs (id, source_id, started_at, status) VALUES (?,?,?,?)",
                (run.id, run.source_id, run.started_at.isoformat(), run.status.value),
            )
        return run

    def finish_run(self, run: CrawlRun) -> None:
        run.finished_at = run.finished_at or datetime.now(UTC)
        with self.conn:
            self.conn.execute(
                """UPDATE crawl_runs SET finished_at=?, status=?, fetched=?, created=?, updated=?,
                   rejected=?, closed=?, error=? WHERE id=?""",
                (
                    run.finished_at.isoformat(),
                    run.status.value,
                    run.fetched,
                    run.created,
                    run.updated,
                    run.rejected,
                    run.closed,
                    run.error,
                    run.id,
                ),
            )

    def get_run(self, run_id: str) -> CrawlRun | None:
        row = self.conn.execute("SELECT * FROM crawl_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        return CrawlRun(
            id=row["id"],
            source_id=row["source_id"],
            started_at=datetime.fromisoformat(row["started_at"]),
            finished_at=datetime.fromisoformat(row["finished_at"]) if row["finished_at"] else None,
            status=CrawlRunStatus(row["status"]),
            fetched=row["fetched"],
            created=row["created"],
            updated=row["updated"],
            rejected=row["rejected"],
            closed=row["closed"],
            error=row["error"],
        )

    # opportunities --------------------------------------------------------
    def upsert_opportunity(self, opp: Opportunity) -> bool:
        """Insert or refresh by fingerprint. Returns True if a new row was created.

        Idempotent: re-running the same crawl updates last_seen_run_id and content but
        never duplicates. A human 'approved' status is never overwritten by a crawl,
        except by a policy REJECT, which always wins.
        """
        existing = self.get_by_fingerprint(opp.fingerprint)
        now = _now()
        if existing is None:
            with self.conn:
                self.conn.execute(
                    """INSERT INTO opportunities (id, fingerprint, canonical_url, source_id, title,
                       organization, deadline, status, candidate_json, decision_json,
                       uncertainties_json, first_seen_run_id, last_seen_run_id, created_at,
                       updated_at, eligibility_json, relevance_category, relevance_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        opp.id,
                        opp.fingerprint,
                        opp.canonical_url,
                        opp.source_id,
                        opp.title,
                        opp.organization,
                        opp.deadline.isoformat() if opp.deadline else None,
                        opp.status.value,
                        opp.candidate.model_dump_json(),
                        opp.decision.model_dump_json(),
                        json.dumps(list(opp.uncertainties)),
                        opp.first_seen_run_id,
                        opp.last_seen_run_id,
                        now,
                        now,
                        opp.eligibility_json,
                        opp.relevance_category,
                        opp.relevance_json,
                    ),
                )
            return True
        status = opp.status
        if existing.status is ReviewStatus.APPROVED and status is not ReviewStatus.REJECTED:
            status = ReviewStatus.APPROVED
        with self.conn:
            self.conn.execute(
                """UPDATE opportunities SET canonical_url=?, title=?, organization=?, deadline=?,
                   status=?, candidate_json=?, decision_json=?, uncertainties_json=?,
                   last_seen_run_id=?, updated_at=?, eligibility_json=?, missing_runs=0,
                   closed_at=NULL, relevance_category=?, relevance_json=? WHERE fingerprint=?""",
                (
                    opp.canonical_url,
                    opp.title,
                    opp.organization,
                    opp.deadline.isoformat() if opp.deadline else None,
                    status.value,
                    opp.candidate.model_dump_json(),
                    opp.decision.model_dump_json(),
                    json.dumps(list(opp.uncertainties)),
                    opp.last_seen_run_id,
                    now,
                    opp.eligibility_json,
                    opp.relevance_category,
                    opp.relevance_json,
                    opp.fingerprint,
                ),
            )
        return False

    def _row_to_opp(self, row: sqlite3.Row) -> Opportunity:
        return Opportunity(
            id=row["id"],
            fingerprint=row["fingerprint"],
            canonical_url=row["canonical_url"],
            source_id=row["source_id"],
            title=row["title"],
            organization=row["organization"],
            deadline=date.fromisoformat(row["deadline"]) if row["deadline"] else None,
            status=ReviewStatus(row["status"]),
            candidate=ListingCandidate.model_validate_json(row["candidate_json"]),
            decision=PolicyDecision.model_validate_json(row["decision_json"]),
            uncertainties=tuple(json.loads(row["uncertainties_json"])),
            first_seen_run_id=row["first_seen_run_id"],
            last_seen_run_id=row["last_seen_run_id"],
            eligibility_json=row["eligibility_json"],
            missing_runs=row["missing_runs"],
            closed_at=datetime.fromisoformat(row["closed_at"]) if row["closed_at"] else None,
            relevance_category=row["relevance_category"],
            relevance_json=row["relevance_json"],
            verification_json=row["verification_json"],
            cross_check_json=row["cross_check_json"],
            cross_check_required=bool(row["cross_check_required"]),
            score_json=row["score_json"],
            derived_as_of=date.fromisoformat(row["derived_as_of"])
            if row["derived_as_of"]
            else None,
        )

    def get(self, opportunity_id: str) -> Opportunity | None:
        row = self.conn.execute(
            "SELECT * FROM opportunities WHERE id=?", (opportunity_id,)
        ).fetchone()
        return self._row_to_opp(row) if row else None

    def update_derived(
        self,
        opportunity_id: str,
        *,
        verification_json: str,
        cross_check_json: str,
        cross_check_required: bool,
        score_json: str,
        as_of: date,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """UPDATE opportunities SET verification_json=?, cross_check_json=?,
                   cross_check_required=?, score_json=?, derived_as_of=? WHERE id=?""",
                (
                    verification_json,
                    cross_check_json,
                    int(cross_check_required),
                    score_json,
                    as_of.isoformat(),
                    opportunity_id,
                ),
            )

    def update_eligibility(self, opportunity_id: str, eligibility_json: str | None) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE opportunities SET eligibility_json=? WHERE id=?",
                (eligibility_json, opportunity_id),
            )

    def update_relevance(self, opportunity_id: str, category: str, relevance_json: str) -> None:
        """Backfill a Rwanda relevance decision (rows stored before migration 0003)."""
        with self.conn:
            self.conn.execute(
                "UPDATE opportunities SET relevance_category=?, relevance_json=? WHERE id=?",
                (category, relevance_json, opportunity_id),
            )

    def set_status(self, opportunity_id: str, status: ReviewStatus) -> None:
        """System status change (e.g. expiry by date). Never sets APPROVED."""
        if status is ReviewStatus.APPROVED:
            raise ValueError("only record_review can approve")
        with self.conn:
            self.conn.execute(
                "UPDATE opportunities SET status=?, updated_at=? WHERE id=? AND status<>?",
                (status.value, _now(), opportunity_id, ReviewStatus.APPROVED.value),
            )

    # generated documents --------------------------------------------------
    def save_document(self, doc: dict[str, object]) -> bool:
        """Insert a generated document once per (opportunity, kind, input hash)."""
        with self.conn:
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO generated_documents (id, opportunity_id, kind, generator,
                   generator_version, model, input_sha256, output_sha256, profile_version,
                   citations_json, content, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    doc["id"],
                    doc["opportunity_id"],
                    doc["kind"],
                    doc["generator"],
                    doc["generator_version"],
                    doc.get("model"),
                    doc["input_sha256"],
                    doc["output_sha256"],
                    doc.get("profile_version"),
                    doc["citations_json"],
                    doc["content"],
                    _now(),
                ),
            )
        return cur.rowcount == 1

    def list_documents(self, opportunity_id: str) -> list[dict[str, object]]:
        rows = self.conn.execute(
            "SELECT * FROM generated_documents WHERE opportunity_id=? ORDER BY created_at",
            (opportunity_id,),
        )
        return [dict(r) for r in rows]

    def list_reviews(self, opportunity_id: str) -> list[dict[str, object]]:
        rows = self.conn.execute(
            "SELECT * FROM review_actions WHERE opportunity_id=? ORDER BY created_at",
            (opportunity_id,),
        )
        return [dict(r) for r in rows]

    # local CV uploads (dashboard) -------------------------------------------
    def save_cv(self, cv: dict[str, object]) -> None:
        """Keep one CV: a new upload replaces the previous one and its confirmed profile."""
        with self.conn:
            self.conn.execute("DELETE FROM cv_uploads")
            self.conn.execute(
                """INSERT INTO cv_uploads (id, filename, sha256, size_bytes, uploaded_at, text,
                   reading_json) VALUES (?,?,?,?,?,?,?)""",
                (
                    cv["id"],
                    cv["filename"],
                    cv["sha256"],
                    cv["size_bytes"],
                    _now(),
                    cv["text"],
                    cv["reading_json"],
                ),
            )

    def latest_cv(self) -> dict[str, object] | None:
        row = self.conn.execute(
            "SELECT * FROM cv_uploads ORDER BY uploaded_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def confirm_cv_profile(self, cv_id: str, profile_json: str) -> None:
        with self.conn:
            cur = self.conn.execute(
                "UPDATE cv_uploads SET confirmed_profile_json=?, confirmed_at=? WHERE id=?",
                (profile_json, _now(), cv_id),
            )
        if cur.rowcount != 1:
            raise KeyError(cv_id)

    def forget_cv(self) -> int:
        with self.conn:
            return self.conn.execute("DELETE FROM cv_uploads").rowcount

    def alert_marks(self) -> set[tuple[str, str]]:
        """(opportunity_id, kind) pairs the student has seen or dismissed."""
        rows = self.conn.execute("SELECT opportunity_id, kind FROM alert_marks").fetchall()
        return {(str(r["opportunity_id"]), str(r["kind"])) for r in rows}

    def mark_alerts(self, pairs: list[tuple[str, str]]) -> int:
        with self.conn:
            cur = self.conn.executemany(
                "INSERT OR IGNORE INTO alert_marks (opportunity_id, kind, marked_at)"
                " VALUES (?, ?, ?)",
                [(oid, kind, _now()) for oid, kind in pairs],
            )
        return cur.rowcount

    def phone_settings(self) -> tuple[str, str, bool] | None:
        """(server, topic, enabled) for phone alerts, or None if never set up."""
        row = self.conn.execute("SELECT server, topic, enabled FROM phone_alerts").fetchone()
        return (str(row["server"]), str(row["topic"]), bool(row["enabled"])) if row else None

    def save_phone_settings(self, server: str, topic: str, enabled: bool) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO phone_alerts (id, server, topic, enabled, created_at)"
                " VALUES (1, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
                " server=excluded.server, topic=excluded.topic, enabled=excluded.enabled",
                (server, topic, int(enabled), _now()),
            )

    def alert_pushes(self) -> set[tuple[str, str]]:
        rows = self.conn.execute("SELECT opportunity_id, kind FROM alert_pushes").fetchall()
        return {(str(r["opportunity_id"]), str(r["kind"])) for r in rows}

    def record_pushes(self, pairs: list[tuple[str, str]]) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT OR IGNORE INTO alert_pushes (opportunity_id, kind, pushed_at)"
                " VALUES (?, ?, ?)",
                [(oid, kind, _now()) for oid, kind in pairs],
            )

    def applications(self) -> dict[str, Application]:
        """The student's tracker, by opportunity id."""
        rows = self.conn.execute("SELECT * FROM applications").fetchall()
        return {
            str(x["opportunity_id"]): Application(
                opportunity_id=str(x["opportunity_id"]),
                status=str(x["status"]),
                applied_at=x["applied_at"],
                replied_at=x["replied_at"],
                note=str(x["note"]),
                updated_at=str(x["updated_at"]),
            )
            for x in rows
        }

    def record_mail(
        self, findings: list[MailFindingRow], read_count: int, error: str | None
    ) -> int:
        """Store new findings and apply the tracker updates they carry.

        Returns how many findings were new. A finding seen before changes nothing, so
        reading the same inbox twice is safe.
        """
        new = 0
        with self.conn:
            for f in findings:
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO mail_findings (id, opportunity_id, kind, decision,"
                    " new_status, sender, subject, received_at, quote, reasons_json, also_json,"
                    " found_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        f.id,
                        f.opportunity_id,
                        f.kind,
                        f.decision,
                        f.new_status,
                        f.sender,
                        f.subject,
                        f.received_at,
                        f.quote,
                        json.dumps(f.reasons),
                        json.dumps(f.also),
                        _now(),
                    ),
                )
                new += cur.rowcount
                if cur.rowcount == 1 and f.decision == "updated" and f.new_status:
                    answered = f.new_status in ("replied", "interview", "offer", "rejected")
                    self.conn.execute(
                        "UPDATE applications SET status=?, updated_at=?,"
                        " applied_at=COALESCE(applied_at, ?),"
                        " replied_at=CASE WHEN ? THEN COALESCE(replied_at, ?) ELSE replied_at END"
                        " WHERE opportunity_id=?",
                        (
                            f.new_status,
                            _now(),
                            f.received_at,
                            answered,
                            f.received_at,
                            f.opportunity_id,
                        ),
                    )
            self.conn.execute(
                "INSERT OR REPLACE INTO mail_checks (checked_at, read_count, matched, updated,"
                " error) VALUES (?,?,?,?,?)",
                (
                    _now(),
                    read_count,
                    len(findings),
                    sum(1 for f in findings if f.decision == "updated"),
                    error,
                ),
            )
        return new

    def get_draft(self, opportunity_id: str) -> dict[str, str] | None:
        row = self.conn.execute(
            "SELECT to_addr, subject, body, updated_at FROM drafts WHERE opportunity_id=?",
            (opportunity_id,),
        ).fetchone()
        return {k: str(row[k]) for k in row.keys()} if row else None  # noqa: SIM118

    def save_draft(self, opportunity_id: str, to_addr: str, subject: str, body: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO drafts (opportunity_id, to_addr, subject, body, updated_at)"
                " VALUES (?,?,?,?,?) ON CONFLICT(opportunity_id) DO UPDATE SET"
                " to_addr=excluded.to_addr, subject=excluded.subject, body=excluded.body,"
                " updated_at=excluded.updated_at",
                (opportunity_id, to_addr, subject, body, _now()),
            )

    def delete_draft(self, opportunity_id: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM drafts WHERE opportunity_id=?", (opportunity_id,))

    def pack(self) -> dict[str, set[str]]:
        """Ready document keys, by listing."""
        out: dict[str, set[str]] = {}
        for r in self.conn.execute("SELECT opportunity_id, item_key FROM pack_items WHERE ready=1"):
            out.setdefault(str(r["opportunity_id"]), set()).add(str(r["item_key"]))
        return out

    def set_pack_item(self, opportunity_id: str, item_key: str, ready: bool) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO pack_items (opportunity_id, item_key, ready, updated_at)"
                " VALUES (?,?,?,?) ON CONFLICT(opportunity_id, item_key) DO UPDATE SET"
                " ready=excluded.ready, updated_at=excluded.updated_at",
                (opportunity_id, item_key, int(ready), _now()),
            )

    def recommenders(self) -> list[dict[str, str | None]]:
        rows = self.conn.execute("SELECT * FROM recommenders ORDER BY updated_at DESC")
        return [{k: (None if r[k] is None else str(r[k])) for k in r.keys()} for r in rows]  # noqa: SIM118

    def save_recommender(
        self,
        name: str,
        role: str,
        opportunity_id: str | None,
        status: str,
        rec_id: str | None = None,
    ) -> str:
        rec_id = rec_id or uuid.uuid4().hex[:12]
        asked = _now()[:10] if status in ("asked", "promised", "sent") else None
        with self.conn:
            self.conn.execute(
                "INSERT INTO recommenders (id, name, role, opportunity_id, status, asked_on,"
                " updated_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET"
                " status=excluded.status, updated_at=excluded.updated_at,"
                " asked_on=COALESCE(recommenders.asked_on, excluded.asked_on)",
                (rec_id, name, role, opportunity_id, status, asked, _now()),
            )
        return rec_id

    def delete_recommender(self, rec_id: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM recommenders WHERE id=?", (rec_id,))

    def mail_findings(self) -> list[MailFindingRow]:
        rows = self.conn.execute("SELECT * FROM mail_findings ORDER BY received_at DESC").fetchall()
        return [
            MailFindingRow(
                id=str(x["id"]),
                opportunity_id=x["opportunity_id"],
                kind=str(x["kind"]),
                decision=str(x["decision"]),
                new_status=x["new_status"],
                sender=str(x["sender"]),
                subject=str(x["subject"]),
                received_at=str(x["received_at"]),
                quote=str(x["quote"]),
                reasons=list(json.loads(x["reasons_json"])),
                also=list(json.loads(x["also_json"])),
            )
            for x in rows
        ]

    def resolve_mail(self, finding_id: str) -> None:
        """You dealt with a finding that needed you; it leaves the "check these" list."""
        with self.conn:
            self.conn.execute(
                "UPDATE mail_findings SET decision='done' WHERE id=? AND decision='review'",
                (finding_id,),
            )

    def last_mail_check(self) -> dict[str, object] | None:
        row = self.conn.execute(
            "SELECT * FROM mail_checks ORDER BY checked_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def set_application(self, opportunity_id: str, status: str | None) -> None:
        """Record a step; None removes the listing from the tracker.

        applied_at is set the first time it is marked applied (or later); replied_at
        the first time an answer is recorded. Going back never erases those dates.
        """
        if status is None:
            with self.conn:
                self.conn.execute(
                    "DELETE FROM applications WHERE opportunity_id=?", (opportunity_id,)
                )
            return
        if status not in STATUSES:
            raise ValueError(f"unknown application status: {status}")
        now = _now()
        applied = None if status == "saved" else now
        replied = now if status in ("replied", "interview", "offer", "rejected") else None
        with self.conn:
            self.conn.execute(
                "INSERT INTO applications"
                " (opportunity_id, status, applied_at, replied_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT(opportunity_id) DO UPDATE SET"
                " status=excluded.status, updated_at=excluded.updated_at,"
                " applied_at=COALESCE(applications.applied_at, excluded.applied_at),"
                " replied_at=COALESCE(applications.replied_at, excluded.replied_at)",
                (opportunity_id, status, applied, replied, now),
            )

    def get_by_fingerprint(self, fingerprint: str) -> Opportunity | None:
        row = self.conn.execute(
            "SELECT * FROM opportunities WHERE fingerprint=?", (fingerprint,)
        ).fetchone()
        return self._row_to_opp(row) if row else None

    def list_opportunities(
        self, status: ReviewStatus | None = None, include_closed: bool = True
    ) -> list[Opportunity]:
        sql = "SELECT * FROM opportunities WHERE 1=1"
        args: list[str] = []
        if status is not None:
            sql += " AND status=?"
            args.append(status.value)
        if not include_closed:
            sql += " AND closed_at IS NULL"
        rows = self.conn.execute(sql + " ORDER BY deadline, title", args)
        return [self._row_to_opp(r) for r in rows]

    def mark_unseen(self, source_id: str, run_id: str, threshold: int) -> int:
        """Count a miss for each open listing of ``source_id`` not seen in ``run_id``.

        A listing missing from ``threshold`` consecutive successful runs gets
        ``closed_at`` set. Rows are never deleted, and a listing that reappears is
        reopened by ``upsert_opportunity``. Returns how many listings closed now.
        """
        now = _now()
        with self.conn:
            self.conn.execute(
                """UPDATE opportunities SET missing_runs = missing_runs + 1, updated_at=?
                   WHERE source_id=? AND last_seen_run_id<>? AND closed_at IS NULL""",
                (now, source_id, run_id),
            )
            cur = self.conn.execute(
                """UPDATE opportunities SET closed_at=?
                   WHERE source_id=? AND closed_at IS NULL AND missing_runs>=?""",
                (now, source_id, threshold),
            )
        return cur.rowcount

    # source health --------------------------------------------------------
    def record_health(self, health: SourceHealth) -> bool:
        """Append one verdict for a run. Recording the same run again is a no-op; existing
        rows are never overwritten. Returns True when a row was written."""
        with self.conn:
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO source_health (run_id, source_id, retrieved_at, state,
                   closing_allowed, reason, http_status, content_type, previous_count,
                   current_count, count_ratio, absolute_change, required_field_coverage,
                   pagination_evidence, warnings_json, fingerprint, adapter_version,
                   error_detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    health.run_id,
                    health.source_id,
                    health.retrieved_at.isoformat(),
                    health.state.value,
                    int(health.closing_allowed),
                    health.reason,
                    health.http_status,
                    health.content_type,
                    health.previous_count,
                    health.current_count,
                    health.count_ratio,
                    health.absolute_change,
                    health.required_field_coverage,
                    health.pagination_evidence,
                    json.dumps(list(health.warnings)),
                    health.fingerprint,
                    health.adapter_version,
                    health.error_detail,
                ),
            )
        return cur.rowcount == 1

    @staticmethod
    def _health(row: sqlite3.Row) -> SourceHealth:
        d = dict(row)
        d["closing_allowed"] = bool(d["closing_allowed"])
        d["warnings"] = tuple(json.loads(d.pop("warnings_json")))
        d["retrieved_at"] = datetime.fromisoformat(d["retrieved_at"])
        return SourceHealth.model_validate(d)

    def last_healthy(self, source_id: str) -> SourceHealth | None:
        row = self.conn.execute(
            """SELECT * FROM source_health WHERE source_id=? AND state=?
               ORDER BY retrieved_at DESC, rowid DESC LIMIT 1""",
            (source_id, SourceHealthState.HEALTHY.value),
        ).fetchone()
        return self._health(row) if row else None

    def health_history(self, source_id: str | None = None) -> list[SourceHealth]:
        """Every recorded verdict, newest first."""
        sql = "SELECT * FROM source_health"
        args: tuple[str, ...] = ()
        if source_id is not None:
            sql += " WHERE source_id=?"
            args = (source_id,)
        rows = self.conn.execute(sql + " ORDER BY retrieved_at DESC, rowid DESC", args)
        return [self._health(r) for r in rows]

    # local app state and freshness ------------------------------------------
    def get_state(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_state(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO app_state (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                (key, value, _now()),
            )

    def first_seen_times(self) -> dict[str, datetime]:
        """When each listing was first found: the start of its first crawl run."""
        rows = self.conn.execute(
            "SELECT o.id AS id, r.started_at AS t FROM opportunities o "
            "JOIN crawl_runs r ON r.id = o.first_seen_run_id"
        ).fetchall()
        return {str(row["id"]): datetime.fromisoformat(str(row["t"])) for row in rows}

    def last_runs(self) -> dict[str, dict[str, object]]:
        """The newest crawl run of each source: when it started and how it ended."""
        rows = self.conn.execute(
            "SELECT source_id, started_at, status FROM crawl_runs r WHERE started_at = "
            "(SELECT MAX(started_at) FROM crawl_runs x WHERE x.source_id = r.source_id)"
        ).fetchall()
        return {
            str(row["source_id"]): {
                "started_at": datetime.fromisoformat(str(row["started_at"])),
                "status": str(row["status"]),
            }
            for row in rows
        }

    def latest_health(self) -> list[SourceHealth]:
        """The newest verdict for each source, worst state first, then by source id."""
        seen: dict[str, SourceHealth] = {}
        for h in self.health_history():
            seen.setdefault(h.source_id, h)
        return sorted(seen.values(), key=lambda h: (_HEALTH_RANK[h.state], h.source_id))

    # human review ---------------------------------------------------------
    def record_review(
        self,
        opportunity_id: str,
        action: str,
        actor: str,
        note: str | None,
        snapshot_json: str | None = None,
    ) -> str | None:
        """The only path to APPROVED. Called from an explicit human action.

        Approval means "ready for manual external action": nothing is submitted. The
        evidence snapshot (the full record as the human saw it) is stored with its
        SHA-256, and the hash is returned.
        """
        new_status = {
            "approve": ReviewStatus.APPROVED,
            "reject": ReviewStatus.REJECTED,
            "mark_uncertain": ReviewStatus.UNCERTAIN,
        }[action]
        row = self.conn.execute(
            "SELECT status, closed_at FROM opportunities WHERE id=?", (opportunity_id,)
        ).fetchone()
        if row is None:
            raise KeyError(opportunity_id)
        if action == "approve" and row["status"] == ReviewStatus.REJECTED.value:
            raise ValueError("a policy-rejected listing cannot be approved without re-review")
        if action == "approve" and row["status"] == ReviewStatus.EXPIRED.value:
            raise ValueError("an expired listing cannot be approved")
        if action == "approve" and row["closed_at"]:
            raise ValueError("a closed listing cannot be approved")
        digest = hashlib.sha256(snapshot_json.encode()).hexdigest() if snapshot_json else None
        with self.conn:
            self.conn.execute(
                "INSERT INTO review_actions (id, opportunity_id, action, actor, note, created_at,"
                " snapshot_json, snapshot_sha256) VALUES (?,?,?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    opportunity_id,
                    action,
                    actor,
                    note,
                    _now(),
                    snapshot_json,
                    digest,
                ),
            )
            self.conn.execute(
                "UPDATE opportunities SET status=?, updated_at=? WHERE id=?",
                (new_status.value, _now(), opportunity_id),
            )
        return digest
