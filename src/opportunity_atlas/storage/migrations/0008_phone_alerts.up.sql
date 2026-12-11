-- Phone alerts, off until the student turns them on. One settings row: the private
-- topic their phone subscribes to in the free ntfy app. alert_pushes records which
-- alert went to the phone, so each is sent once. Only public listing details are
-- sent (title, organization, deadline, official link); never the CV or the profile.
CREATE TABLE phone_alerts (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    server     TEXT NOT NULL,
    topic      TEXT NOT NULL,
    enabled    INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE alert_pushes (
    opportunity_id TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('new_match','deadline_7','deadline_2')),
    pushed_at      TEXT NOT NULL,
    PRIMARY KEY (opportunity_id, kind)
);
