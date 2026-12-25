import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from .auth import hasher, matches
from .models import Health


@contextmanager
def database(root):
    path = root / "proxyhub.db"
    first = not path.exists()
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
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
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
        except Exception:
            raise RuntimeError("数据库、管理员凭据或检测设置损坏，请检查备份") from None
        path.chmod(0o600)
        yield db, username, encoded, health
