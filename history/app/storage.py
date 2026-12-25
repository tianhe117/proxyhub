import fcntl
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from ipaddress import ip_address
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    ValidationError,
    field_validator,
)

hasher = PasswordHasher()
DB = "proxyhub.sqlite3"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Web(Model):
    listen: str = "0.0.0.0"
    port: int = Field(8080, ge=1, le=65535)

    @field_validator("listen")
    @classmethod
    def address(cls, v):
        return str(ip_address(v))


Username = Annotated[str, Field(pattern=r"\S")]


class Auth(Model):
    username: Username
    password_hash: str

    @field_validator("password_hash")
    @classmethod
    def check_hash(cls, v):
        if not v.startswith("$argon2id$"):
            raise ValueError("无效的密码哈希")
        # Let Argon2 decode the entire hash. A password mismatch is expected.
        try:
            hasher.verify(v, "")
        except VerifyMismatchError:
            pass
        except (InvalidHashError, VerificationError):
            raise ValueError("无效的密码哈希") from None
        return v


class Health(Model):
    url: str = "https://www.gstatic.com/generate_204"
    interval_s: int = Field(60, ge=10, le=3600)
    timeout_s: int = Field(5, ge=1, le=30)
    expected_status: int = Field(204, ge=100, le=599)
    check_when_idle: bool = True

    @field_validator("url")
    @classmethod
    def https(cls, v):
        if (
            not v.lower().startswith("https://")
            or HttpUrl(v).scheme != "https"
            or any(c.isspace() for c in v)
        ):
            raise ValueError("检测地址必须使用 HTTPS")
        return v


class Supervisor(Model):
    interval_s: int = Field(15, gt=0)


class Settings(Model):
    auth: Auth
    web: Web = Web()
    health: Health = Health()
    supervisor: Supervisor = Supervisor()

    def public(self):
        return self.model_dump(exclude={"auth"}) | {"username": self.auth.username}


def save(path: Path, settings: Settings):
    with NamedTemporaryFile(
        mode="w", encoding="utf8", dir=path.parent, delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            f.write(settings.model_dump_json(indent=2))
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def load(root: Path):
    path = root / "settings.json"
    if not path.exists():
        if (root / DB).exists():
            raise ValueError("已有数据库，请恢复 settings.json")
        config = Settings(
            auth=Auth(username="admin", password_hash=hasher.hash("tianhe"))
        )
        save(path, config)
        return config
    try:
        raw = json.loads(path.read_text(encoding="utf8"))
        config = Settings.model_validate(raw)
    except ValidationError as e:
        err = e.errors()[0]
        field = (
            ".".join(map(str, err["loc"]))
            if err["type"] != "extra_forbidden"
            else "未知配置项"
        )
        raise ValueError(f"settings.json {field} 校验失败 ({err['type']})") from None
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError("settings.json 格式错误") from None
    if raw != config.model_dump():
        save(path, config)
    return config


@contextmanager
def database(root: Path):
    with closing(sqlite3.connect(root / DB)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db


@contextmanager
def initialize(root: Path):
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (root / "instance.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("数据目录已被其他实例使用") from None
        config = load(root)
        for folder in ("bin", "runtime/core", "tmp", "logs"):
            (root / folder).mkdir(parents=True, exist_ok=True, mode=0o700)
        with database(root) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if (
                version == 0
                and not db.execute("SELECT 1 FROM sqlite_master").fetchone()
            ):
                db.executescript(Path(__file__).with_name("schema.sql").read_text())
            elif version != 1:
                raise ValueError("数据库版本不匹配")
        yield config
