BEGIN;
PRAGMA user_version = 1;
CREATE TABLE admin (
    id INTEGER PRIMARY KEY CHECK(id=1),
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL
);
CREATE TABLE settings (
    id INTEGER PRIMARY KEY CHECK(id=1),
    health TEXT NOT NULL
);
CREATE TABLE nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    protocol TEXT NOT NULL,
    params TEXT NOT NULL
);
CREATE TABLE outbounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('DIRECT','MANUAL')),
    default_node_id INTEGER REFERENCES nodes
);
CREATE UNIQUE INDEX single_direct ON outbounds(type) WHERE type='DIRECT';
INSERT INTO outbounds(name,type) VALUES('DIRECT','DIRECT');
CREATE TABLE outbound_members (
    outbound_id INTEGER NOT NULL REFERENCES outbounds,
    node_id INTEGER NOT NULL REFERENCES nodes,
    position INTEGER NOT NULL,
    PRIMARY KEY(outbound_id,node_id),
    UNIQUE(outbound_id,position)
);
CREATE TABLE inbounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    protocol TEXT NOT NULL,
    port INTEGER NOT NULL UNIQUE CHECK(port BETWEEN 1 AND 9999),
    options TEXT NOT NULL,
    outbound_id INTEGER REFERENCES outbounds
);
