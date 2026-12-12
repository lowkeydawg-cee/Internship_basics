-- The student's own application tracker. One row per listing they saved or applied
-- to. BackToIt does not apply: the student applies on the official page and records
-- it here. applied_at is when they first marked it applied; replied_at when a reply
-- was recorded. Notes are private and stay on this computer.
CREATE TABLE applications (
    opportunity_id TEXT PRIMARY KEY,
    status         TEXT NOT NULL CHECK (status IN
                     ('saved','applied','replied','interview','offer','rejected','withdrawn')),
    applied_at     TEXT,
    replied_at     TEXT,
    note           TEXT NOT NULL DEFAULT '',
    updated_at     TEXT NOT NULL
);
