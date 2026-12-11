-- Small key/value store for local app state (one local user): the last dashboard
-- visit, used for "new since your last visit". Holds no CV or candidate data.
CREATE TABLE app_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
