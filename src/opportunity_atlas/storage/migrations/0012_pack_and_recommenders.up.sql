-- "What to send": which required documents you have ready, per listing.
CREATE TABLE pack_items (
    opportunity_id TEXT NOT NULL,
    item_key       TEXT NOT NULL,
    ready          INTEGER NOT NULL DEFAULT 0,
    updated_at     TEXT NOT NULL,
    PRIMARY KEY (opportunity_id, item_key)
);
-- People you ask for recommendation letters. Name and role only: no contact details.
CREATE TABLE recommenders (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    role           TEXT NOT NULL DEFAULT '',
    opportunity_id TEXT,
    status         TEXT NOT NULL CHECK (status IN ('to_ask','asked','promised','sent','declined')),
    asked_on       TEXT,
    updated_at     TEXT NOT NULL
);
