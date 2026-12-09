-- One health verdict per source per discovery run. Append-only: rows are never
-- updated or deleted, so the history of every source stays auditable.
CREATE TABLE source_health (
    run_id                  TEXT PRIMARY KEY REFERENCES crawl_runs (id),
    source_id               TEXT NOT NULL,
    retrieved_at            TEXT NOT NULL,
    state                   TEXT NOT NULL CHECK (state IN
                              ('healthy','degraded','parser_broken','blocked','failed')),
    closing_allowed         INTEGER NOT NULL CHECK (closing_allowed IN (0, 1)),
    reason                  TEXT NOT NULL,
    http_status             INTEGER,
    content_type            TEXT,
    previous_count          INTEGER,
    current_count           INTEGER,
    count_ratio             REAL,
    absolute_change         INTEGER,
    required_field_coverage REAL,
    pagination_evidence     TEXT,
    warnings_json           TEXT NOT NULL,
    fingerprint             TEXT,
    adapter_version         TEXT NOT NULL,
    error_detail            TEXT,
    CHECK (closing_allowed = 0 OR (state = 'healthy' AND current_count > 0))
);
CREATE INDEX idx_source_health_source ON source_health (source_id, retrieved_at);
