-- CVs uploaded on the local dashboard. Stored only in this local database; never sent
-- anywhere. Contact details are redacted before the text is stored.
CREATE TABLE cv_uploads (
    id                      TEXT PRIMARY KEY,
    filename                TEXT NOT NULL,
    sha256                  TEXT NOT NULL,
    size_bytes              INTEGER NOT NULL,
    uploaded_at             TEXT NOT NULL,
    text                    TEXT NOT NULL,
    reading_json            TEXT NOT NULL,
    confirmed_profile_json  TEXT,
    confirmed_at            TEXT
);
