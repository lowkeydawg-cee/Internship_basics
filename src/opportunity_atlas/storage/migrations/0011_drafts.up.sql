-- Your edited application drafts, one per listing. Stays on this computer; BackToIt
-- never sends them. Gaps written as [[...]] must be filled before a send link appears.
CREATE TABLE drafts (
    opportunity_id TEXT PRIMARY KEY,
    to_addr        TEXT NOT NULL DEFAULT '',
    subject        TEXT NOT NULL,
    body           TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
