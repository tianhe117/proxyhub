import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .auth import hasher, matches
from .models import Health


@contextmanager
def database(root):
    path = root / "proxyhub.db"
    first = not path.exists()
    if first and (root / "proxyhub.lock").stat().st_size:
        raise RuntimeError("已初始化目录缺少数据库，请恢复备份")
    if first:
        path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(path, check_same_thread=False)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if first:
                with db:
                    db.executescript(Path(__file__).with_name("schema.sql").read_text())
                    db.execute("INSERT INTO admin VALUES(1,?,?)", ("admin", hasher.hash("tianhe")))
                    db.execute("INSERT INTO settings VALUES(1,?)", (Health().model_dump_json(),))
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (1, 2, 3, 4, 5):
                raise ValueError
            username, encoded = db.execute(
                "SELECT username,password_hash FROM admin WHERE id=1"
            ).fetchone()
            if not username.strip() or not encoded.startswith("$argon2id$"):
                raise ValueError
            # A mismatch is normal. An invalid encoding must abort startup.
            matches(encoded, "")
            row = db.execute("SELECT health FROM settings WHERE id=1").fetchone()
            health = Health.model_validate_json(row[0]) if row else Health()
            if version == 1:
                with db:
                    db.executescript(Path(__file__).with_name("subscriptions.sql").read_text())
            if version < 3:
                db.execute("PRAGMA foreign_keys=OFF")
                try:
                    with db:
                        db.executescript(Path(__file__).with_name("auto.sql").read_text())
                        if db.execute("PRAGMA foreign_key_check").fetchone():
                            raise ValueError
                finally:
                    db.execute("PRAGMA foreign_keys=ON")
            if version < 4:
                with db:
                    db.execute("BEGIN")
                    db.execute(
                        "ALTER TABLE subscriptions ADD COLUMN reset_cycle_months INTEGER "
                        "CHECK(reset_cycle_months IN (1, 3, 6, 12))"
                    )
                    db.execute("PRAGMA user_version=4")
            if version < 5:
                with db:
                    db.execute("BEGIN")
                    db.execute("ALTER TABLE subscriptions ADD COLUMN note TEXT NOT NULL DEFAULT ''")
                    db.execute("PRAGMA user_version=5")
        except Exception:
            raise RuntimeError("数据库、管理员凭据或检测设置损坏，请检查备份") from None
        (root / "proxyhub.lock").write_text("initialized\n")
        path.chmod(0o600)
        yield db, username, encoded, health


class Network:
    """One committed snapshot. Build candidates separately while waiting for cores."""

    def __init__(self, db):

        self.subscriptions = {}
        self.ins = {}
        self.outs = {}
        self.nodes = {}
        for table, items, field in (
            ("subscriptions", self.subscriptions, "environment"),
            ("nodes", self.nodes, "params"),
            ("outbounds", self.outs, None),
            ("inbounds", self.ins, "options"),
        ):
            for row in db.execute(f"SELECT * FROM {table} ORDER BY id"):
                item = dict(row)
                if field:
                    item[field] = json.loads(item[field])
                else:
                    item["node_ids"] = []
                items[item["id"]] = item
        for oid, nid in db.execute(
            "SELECT outbound_id,node_id FROM outbound_members ORDER BY position"
        ):
            self.outs[oid]["node_ids"].append(nid)

    def source_nodes(self, sid):
        return {k: node for k, node in self.nodes.items() if node.get("subscription_id") == sid}

    def bindings(self, oid):
        return [i for i in self.ins.values() if i["outbound_id"] == oid]

    @staticmethod
    def next_id(db, table):
        row = db.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone()
        return row[0] + 1 if row else 1

    def commit(self, db, old):

        tables = (
            ("subscriptions", old.subscriptions, self.subscriptions),
            ("nodes", old.nodes, self.nodes),
            ("outbounds", old.outs, self.outs),
            ("inbounds", old.ins, self.ins),
        )
        with db:
            # Update members and defaults before deleting their old nodes.
            for table, before, after in tables:
                for key, item in after.items():
                    if json.dumps(before.get(key), sort_keys=True) == json.dumps(
                        item, sort_keys=True
                    ):
                        continue
                    values = dict(item)
                    members = values.pop("node_ids", None)
                    for field in ("options", "params", "environment"):
                        if field in values:
                            values[field] = json.dumps(values[field], allow_nan=False)
                    columns = ",".join(values)
                    params = ",".join(":" + k for k in values)
                    changes = ",".join(f"{k}=excluded.{k}" for k in values if k != "id")
                    db.execute(
                        f"INSERT INTO {table} ({columns}) VALUES ({params}) ON CONFLICT(id) DO UPDATE SET {changes}",
                        values,
                    )
                    if members is not None:
                        db.execute("DELETE FROM outbound_members WHERE outbound_id=?", (key,))
                        db.executemany(
                            "INSERT INTO outbound_members VALUES(?,?,?)",
                            ((key, nid, pos) for pos, nid in enumerate(members)),
                        )

            for table, before, after in reversed(tables):
                for key in before.keys() - after.keys():
                    if table == "outbounds":
                        db.execute("DELETE FROM outbound_members WHERE outbound_id=?", (key,))
                    db.execute(f"DELETE FROM {table} WHERE id=?", (key,))
