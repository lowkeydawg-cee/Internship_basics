-- Portable between SQLite (local/tests) and PostgreSQL (Supabase).
CREATE TABLE crawl_runs (
    id            TEXT PRIMARY KEY,
    source_id     TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    status        TEXT NOT NULL CHECK (status IN ('running','succeeded','failed','skipped')),
    fetched       INTEGER NOT NULL DEFAULT 0,
    created       INTEGER NOT NULL DEFAULT 0,
    updated       INTEGER NOT NULL DEFAULT 0,
    rejected      INTEGER NOT NULL DEFAULT 0,
    error         TEXT
);
CREATE INDEX idx_crawl_runs_source ON crawl_runs (source_id, started_at);

CREATE TABLE opportunities (
    id                 TEXT PRIMARY KEY,
    fingerprint        TEXT NOT NULL UNIQUE,
    canonical_url      TEXT NOT NULL,
    source_id          TEXT NOT NULL,
    title              TEXT NOT NULL,
    organization       TEXT,
    deadline           TEXT,
    status             TEXT NOT NULL CHECK (status IN
                         ('needs_review','uncertain','rejected','expired','approved')),
    candidate_json     TEXT NOT NULL,
    decision_json      TEXT NOT NULL,
    uncertainties_json TEXT NOT NULL,
    first_seen_run_id  TEXT NOT NULL REFERENCES crawl_runs (id),
    last_seen_run_id   TEXT NOT NULL REFERENCES crawl_runs (id),
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX idx_opportunities_status ON opportunities (status, deadline);

-- Every human decision, append-only. Approval is never inferred.
CREATE TABLE review_actions (
    id              TEXT PRIMARY KEY,
    opportunity_id  TEXT NOT NULL REFERENCES opportunities (id),
    action          TEXT NOT NULL CHECK (action IN ('approve','reject','mark_uncertain')),
    actor           TEXT NOT NULL,
    note            TEXT,
    created_at      TEXT NOT NULL
);
