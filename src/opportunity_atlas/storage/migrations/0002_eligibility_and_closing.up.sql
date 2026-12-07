-- Eligibility result (JSON, NULL when no profile is configured) and closed-listing tracking.
ALTER TABLE opportunities ADD COLUMN eligibility_json TEXT;
ALTER TABLE opportunities ADD COLUMN missing_runs INTEGER NOT NULL DEFAULT 0;
ALTER TABLE opportunities ADD COLUMN closed_at TEXT;
CREATE INDEX idx_opportunities_source_open ON opportunities (source_id, closed_at);
ALTER TABLE crawl_runs ADD COLUMN closed INTEGER NOT NULL DEFAULT 0;
