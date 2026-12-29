BEGIN;
CREATE TABLE subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    include TEXT NOT NULL,
    exclude TEXT NOT NULL,
    upload INTEGER,
    download INTEGER,
    total INTEGER,
    expire TEXT,
    refreshed_at TEXT,
    synced_at TEXT,
    refresh_error TEXT,
    sync_error TEXT,
    raw TEXT,
    environment TEXT NOT NULL,
    summary TEXT
);
ALTER TABLE nodes ADD COLUMN subscription_id INTEGER REFERENCES subscriptions;
CREATE UNIQUE INDEX source_name ON nodes(subscription_id, name);
PRAGMA user_version = 2;
COMMIT;
