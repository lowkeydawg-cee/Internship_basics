-- Alerts the student has dealt with: a "new match" they have seen, or a deadline
-- reminder they dismissed. One row per listing and alert kind. Nothing here is sent
-- anywhere: alerts are shown on the dashboard, printed by `backtoit alerts`, and put
-- in a calendar file the student imports themselves.
CREATE TABLE alert_marks (
    opportunity_id TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('new_match','deadline_7','deadline_2')),
    marked_at      TEXT NOT NULL,
    PRIMARY KEY (opportunity_id, kind)
);
