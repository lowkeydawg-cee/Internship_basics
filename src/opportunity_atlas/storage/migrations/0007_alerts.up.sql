-- Alerts the student has dealt with: a "new match" they have seen, or a deadline
-- reminder they dismissed. One row per listing and alert kind. Alerts are shown on the
-- dashboard, printed by `backtoit alerts`, put in a calendar file, and (only if the
-- student turns it on, migration 0008) pushed to their phone.
CREATE TABLE alert_marks (
    opportunity_id TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('new_match','deadline_7','deadline_2')),
    marked_at      TEXT NOT NULL,
    PRIMARY KEY (opportunity_id, kind)
);
