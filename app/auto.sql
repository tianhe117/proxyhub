BEGIN IMMEDIATE;
CREATE TABLE new_outbounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('DIRECT','MANUAL','AUTO')),
    default_node_id INTEGER REFERENCES nodes
);
INSERT INTO new_outbounds SELECT * FROM outbounds;
-- Keep IDs of deleted objects retired as well.
UPDATE sqlite_sequence SET seq=(SELECT seq FROM sqlite_sequence WHERE name='outbounds')
WHERE name='new_outbounds';
DROP TABLE outbounds;
ALTER TABLE new_outbounds RENAME TO outbounds;
CREATE UNIQUE INDEX single_direct ON outbounds(type) WHERE type='DIRECT';
PRAGMA user_version = 3;
