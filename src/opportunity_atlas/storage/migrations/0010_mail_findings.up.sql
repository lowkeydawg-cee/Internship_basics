-- What the read-only inbox reader found about the student's applications. Only mail
-- that matches a tracked application is kept, and only its sender, subject, date and
-- one short quote: never the full message. id is a hash of the Message-ID, so reading
-- the same mail twice changes nothing.
CREATE TABLE mail_findings (
    id             TEXT PRIMARY KEY,
    opportunity_id TEXT,
    kind           TEXT NOT NULL,
    decision       TEXT NOT NULL CHECK (decision IN ('updated','noted','review','suspicious','done')),
    new_status     TEXT,
    sender         TEXT NOT NULL,
    subject        TEXT NOT NULL,
    received_at    TEXT NOT NULL,
    quote          TEXT NOT NULL,
    reasons_json   TEXT NOT NULL DEFAULT '[]',
    also_json      TEXT NOT NULL DEFAULT '[]',
    found_at       TEXT NOT NULL
);
CREATE INDEX mail_findings_opp ON mail_findings (opportunity_id, received_at);

CREATE TABLE mail_checks (
    checked_at TEXT PRIMARY KEY,
    read_count INTEGER NOT NULL,
    matched    INTEGER NOT NULL,
    updated    INTEGER NOT NULL,
    error      TEXT
);
