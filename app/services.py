import json
import secrets
import sqlite3
import time
from ipaddress import ip_address
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .mihomo import Problem
from .storage import Model, Username, database


class User(Model):
    username: Username
    password: Username


class VMUser(Model):
    username: Username
    uuid: str
    alterId: int = Field(ge=0)


class Inbound(Model):
    name: Username
    kind: Literal["mixed", "http", "socks", "vmess", "shadowsocks"]
    listen: str
    port: int = Field(ge=1, le=65535)
    auth: dict | None = None

    @model_validator(mode="after")
    def validate_listener(self):
        ip = ip_address(self.listen)
        self.listen = str(getattr(ip, "ipv4_mapped", None) or ip)
        if self.auth is None:
            if "auth" in self.model_fields_set:
                raise ValueError()
            return self
        if self.kind == "shadowsocks":
            if set(self.auth) != {"cipher", "password"} or not all(
                isinstance(v, str) and v.strip() for v in self.auth.values()
            ):
                raise ValueError()
            return self
        if set(self.auth) != {"users"} or not isinstance(self.auth["users"], list):
            raise ValueError()
        users = self.auth["users"]
        vm = self.kind == "vmess"
        if vm and not users:
            raise ValueError()
        for user in users:
            if vm:
                UUID(VMUser.model_validate(user).uuid)
            else:
                User.model_validate(user)
        if len({u["username"] for u in users}) != len(users):
            raise ValueError()
        return self


class Target(Model):
    kind: Literal["direct"]


class Route(Model):
    inbound_id: int = Field(gt=0)
    target: Target


class Delete(Model):
    resource: Literal["inbounds", "routes"]
    id: int = Field(gt=0)


def find(items, key, field="id"):
    for item in items:
        if item[field] == key:
            return item
    raise Problem("对象不存在，请刷新", "not_found", 404)


def overlaps(left, right):
    a, b = ip_address(left), ip_address(right)
    if a.version != b.version:
        # A dual-stack wildcard may also accept IPv4.
        return "::" in (left, right)
    return a == b or a.is_unspecified or b.is_unspecified


def snapshot(db, private=False):
    db.row_factory = sqlite3.Row
    routes = []
    for row in db.execute("SELECT * FROM route ORDER BY inbound_id"):
        target = {"kind": row["target_kind"]}
        if row["outbound_id"] is not None:
            target["id"] = row["outbound_id"]
        routes.append({"inbound_id": row["inbound_id"], "target": target})
    targets = {r["inbound_id"]: r["target"] for r in routes}
    entries = []
    for row in db.execute("SELECT * FROM inbound ORDER BY id"):
        entry = dict(row)
        auth = json.loads(entry.pop("auth_json"))
        if private:
            Inbound.model_validate(
                {k: v for k, v in entry.items() if k != "id"} | {"auth": auth}
            )
            entry["auth"] = auth
        entry.update(
            auth_configured=bool(auth.get("users") or auth.get("password")),
            bound=row["id"] in targets,
            target=targets.get(row["id"]),
        )
        entries.append(entry)
    return {"routes": routes, "inbounds": entries, "nodes": [], "outbounds": []}


def read(root, private=False):
    with database(root) as db:
        db.execute("BEGIN")
        return snapshot(db, private)


def save_inbound(db, web, body, key):
    items = snapshot(db)["inbounds"]
    old = find(items, key) if key is not None else None
    for item in items + [dict(name="管理服务", **web.model_dump())]:
        if "id" in item and item["id"] == key:
            continue
        if body.port == item["port"] and overlaps(item["listen"], body.listen):
            raise Problem(f"端口与 {item['name']} 冲突", "port_conflict", 409)
    if body.auth is None:
        if not old or old["kind"] != body.kind:
            raise Problem("请明确设置认证方式")
        auth = db.execute(
            "SELECT auth_json FROM inbound WHERE id=?", (key,)
        ).fetchone()[0]
    else:
        auth = json.dumps(body.auth)
    values = (body.name, body.kind, body.listen, body.port, auth)
    if old:
        db.execute(
            "UPDATE inbound SET name=?,kind=?,listen=?,port=?,auth_json=? WHERE id=?",
            (*values, key),
        )
    else:
        key = db.execute(
            "INSERT INTO inbound(name,kind,listen,port,auth_json) VALUES(?,?,?,?,?)",
            values,
        ).lastrowid
    return find(snapshot(db)["inbounds"], key)


def save_route(db, body, key):
    if key is not None and body.inbound_id != key:
        raise Problem("不能更换入口")
    item = find(snapshot(db)["inbounds"], body.inbound_id)
    if item["bound"] != (key is not None):
        raise Problem("路由已变化，请刷新", "state_conflict", 409)
    db.execute(
        "INSERT OR REPLACE INTO route VALUES(?,?,NULL)",
        (body.inbound_id, body.target.kind),
    )
    return body.model_dump()


def impact(data, body):
    item = find(data["inbounds"], body.id)
    if body.resource == "routes" and not item["bound"]:
        raise Problem("路由不存在", "not_found", 404)
    return {
        "action": "delete_" + body.resource.removesuffix("s"),
        "removed_route_inbound_ids": [body.id] if item["bound"] else [],
        "removed_outbound_ids": [],
        "default_changes": [],
        "counts": {"added": 0, "changed": 0, "removed": 0, "skipped": 0},
        "nodes": {"added": [], "changed": [], "removed": [], "skipped": []},
    }


class Previews:
    def __init__(self):
        self.pending = {}

    def create(self, sid, data, body):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[1] > now}
        result = impact(data, body)
        token = secrets.token_urlsafe()
        self.pending[token] = sid, now + 600, body, result
        return result | {"preview_token": token}

    def consume(self, sid, token, db=None):
        stale = Problem("预览已失效，请重新预览", "preview_stale", 409)
        if token not in self.pending or self.pending[token][0] != sid:
            raise stale
        _, expires, body, result = self.pending.pop(token)
        if db is None:
            return
        db.execute("BEGIN IMMEDIATE")
        if expires <= time.monotonic() or result != impact(snapshot(db), body):
            raise stale
        sql = (
            "DELETE FROM inbound WHERE id=?"
            if body.resource == "inbounds"
            else "DELETE FROM route WHERE inbound_id=?"
        )
        db.execute(sql, (body.id,))
        return {
            "removed_routes": len(result["removed_route_inbound_ids"]),
            "removed_inbounds": int(body.resource == "inbounds"),
        }
