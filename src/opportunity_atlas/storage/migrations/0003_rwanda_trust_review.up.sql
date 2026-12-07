-- Rwanda relevance, verification, cross-checks, scores, approval snapshots, documents.
ALTER TABLE opportunities ADD COLUMN relevance_category TEXT;
ALTER TABLE opportunities ADD COLUMN relevance_json TEXT;
ALTER TABLE opportunities ADD COLUMN verification_json TEXT;
ALTER TABLE opportunities ADD COLUMN cross_check_json TEXT;
ALTER TABLE opportunities ADD COLUMN cross_check_required INTEGER NOT NULL DEFAULT 0;
ALTER TABLE opportunities ADD COLUMN score_json TEXT;
ALTER TABLE opportunities ADD COLUMN derived_as_of TEXT;
CREATE INDEX idx_opportunities_relevance ON opportunities (relevance_category, status);

ALTER TABLE review_actions ADD COLUMN snapshot_json TEXT;
ALTER TABLE review_actions ADD COLUMN snapshot_sha256 TEXT;

CREATE TABLE generated_documents (
    id                 TEXT PRIMARY KEY,
    opportunity_id     TEXT NOT NULL REFERENCES opportunities (id),
    kind               TEXT NOT NULL,
    generator          TEXT NOT NULL,
    generator_version  TEXT NOT NULL,
    model              TEXT,
    input_sha256       TEXT NOT NULL,
    output_sha256      TEXT NOT NULL,
    profile_version    INTEGER,
    citations_json     TEXT NOT NULL,
    content            TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    UNIQUE (opportunity_id, kind, input_sha256)
);
