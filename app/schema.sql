PRAGMA foreign_keys = ON;
BEGIN;
CREATE TABLE subscription (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL CHECK(length(trim(name))>0),
  url TEXT NOT NULL,
  include_terms TEXT NOT NULL DEFAULT '',
  exclude_terms TEXT NOT NULL DEFAULT '',
  upload_bytes INTEGER, download_bytes INTEGER, total_bytes INTEGER,
  expires_at INTEGER, refreshed_at INTEGER, synced_at INTEGER
);
CREATE TABLE node (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  subscription_id INTEGER REFERENCES subscription(id) ON DELETE RESTRICT,
  name TEXT NOT NULL COLLATE BINARY CHECK(length(trim(name))>0),
  params_json TEXT NOT NULL,
  UNIQUE(subscription_id,name)
);
CREATE TABLE inbound (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('http','socks','mixed','shadowsocks','vmess')),
  listen TEXT NOT NULL,
  port INTEGER NOT NULL CHECK(port BETWEEN 1 AND 65535),
  auth_json TEXT NOT NULL,
  UNIQUE(listen,port)
);
CREATE TABLE outbound (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('manual','auto')),
  default_node_id INTEGER,
  CHECK((kind='manual' AND default_node_id IS NOT NULL) OR
        (kind='auto' AND default_node_id IS NULL)),
  FOREIGN KEY(id,default_node_id) REFERENCES member(outbound_id,node_id)
    DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE member (
  outbound_id INTEGER NOT NULL REFERENCES outbound(id) ON DELETE CASCADE,
  node_id INTEGER NOT NULL REFERENCES node(id) ON DELETE RESTRICT,
  position INTEGER NOT NULL CHECK(position>0),
  PRIMARY KEY(outbound_id,node_id),
  UNIQUE(outbound_id,position)
);
CREATE INDEX member_by_node ON member(node_id);
CREATE TABLE route (
  inbound_id INTEGER PRIMARY KEY REFERENCES inbound(id) ON DELETE CASCADE,
  target_kind TEXT NOT NULL,
  outbound_id INTEGER REFERENCES outbound(id) ON DELETE CASCADE,
  CHECK ((target_kind = 'direct' AND outbound_id IS NULL)
      OR (target_kind = 'outbound' AND outbound_id IS NOT NULL))
) WITHOUT ROWID;
CREATE INDEX route_by_outbound ON route(outbound_id);
PRAGMA user_version = 1;
COMMIT;
