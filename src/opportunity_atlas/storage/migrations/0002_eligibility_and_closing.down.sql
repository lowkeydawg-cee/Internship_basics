ALTER TABLE crawl_runs DROP COLUMN closed;
DROP INDEX idx_opportunities_source_open;
ALTER TABLE opportunities DROP COLUMN closed_at;
ALTER TABLE opportunities DROP COLUMN missing_runs;
ALTER TABLE opportunities DROP COLUMN eligibility_json;
