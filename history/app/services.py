import json
import secrets
import sqlite3
import time
from ipaddress import ip_address
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from . import nodes, subscriptions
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
    kind: Literal["direct", "outbound"]
    id: int | None = Field(None, gt=0)

    @model_validator(mode="after")
    def check_reference(self):
        if (self.kind == "direct" and "id" in self.model_fields_set) or (
            self.kind == "outbound" and not self.id
        ):
            raise ValueError()
        return self


class Route(Model):
    inbound_id: int = Field(gt=0)
    target: Target


class Delete(Model):
    resource: Literal["inbounds", "routes", "nodes", "outbounds", "subscriptions"]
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
    pool = []
    for row in db.execute(
        "SELECT n.*,s.name AS source_name FROM node n LEFT JOIN subscription s ON s.id=n.subscription_id ORDER BY n.id"
    ):
        item = dict(row)
        params = json.loads(item.pop("params_json"))
        if private:
            nodes.validate(params | {"name": item["name"]})
            item["params"] = params
        item.update(nodes.public(params | {"name": item["name"]}))
        item.update(health="unknown", delay_ms=None, checked_at=None, error=None)
        pool.append(item)
    groups = {}
    for row in db.execute("SELECT * FROM outbound ORDER BY id"):
        groups[row["id"]] = dict(
            row,
            node_ids=[],
            inbound_ids=[],
            current_node_id=None,
            all_unavailable=False,
        )
    for group, node in db.execute(
        "SELECT outbound_id,node_id FROM member ORDER BY position"
    ):
        groups[group]["node_ids"].append(node)
    for i, target in targets.items():
        if "id" in target:
            groups[target["id"]]["inbound_ids"].append(i)
    sources = []
    for row in db.execute(
        "SELECT s.*, (SELECT count(*) FROM node WHERE subscription_id=s.id) AS node_count FROM subscription s ORDER BY id"
    ):
        item = dict(row)
        item.pop("url")
        item["url_masked"] = "https://••••"
        sources.append(item)
    return {
        "subscriptions": sources,
        "routes": routes,
        "inbounds": entries,
        "nodes": pool,
        "outbounds": list(groups.values()),
    }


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
            raise Problem(
                f"端口与 {item['name']} 冲突",
                "port_conflict",
                409,
                log_message=f"入站端口 {body.port} 冲突",
            )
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
        raise Problem("不能更换入站")
    data = snapshot(db)
    item = find(data["inbounds"], body.inbound_id)
    if body.target.id is not None:
        find(data["outbounds"], body.target.id)
    if item["bound"] != (key is not None):
        raise Problem("路由已变化，请刷新", "state_conflict", 409)
    db.execute(
        "INSERT OR REPLACE INTO route VALUES(?,?,?)",
        (body.inbound_id, body.target.kind, body.target.id),
    )
    return body.model_dump(exclude_none=True)


class Outbound(Model):
    name: Username
    kind: Literal["manual", "auto"] = "manual"
    node_ids: list[int] = Field(min_length=1)
    default_node_id: int | None = None


def editable_node(data, key):
    item = find(data["nodes"], key)
    if item["subscription_id"] is not None:
        raise Problem("订阅节点只读")
    return item


def save_node(db, node, key):
    name = node.pop("name")
    params = json.dumps(node, ensure_ascii=False)
    if key is None:
        key = db.execute(
            "INSERT INTO node(name,params_json) VALUES(?,?)", (name, params)
        ).lastrowid
    else:
        editable_node(snapshot(db), key)
        db.execute(
            "UPDATE node SET name=?, params_json=? WHERE id=?", (name, params, key)
        )
    return find(snapshot(db)["nodes"], key)


def group_plan(data, body, key):
    old = find(data["outbounds"], key) if key is not None else None
    ids = body.node_ids
    if len(ids) != len(set(ids)) or not set(ids) <= {n["id"] for n in data["nodes"]}:
        raise Problem("节点池存在重复或无效成员")
    default = body.default_node_id
    if body.kind == "auto":
        if default is not None:
            raise Problem("自动出站不能指定默认节点")
        return None, []
    if default is not None and default not in ids:
        raise Problem("默认节点必须属于节点池")
    previous = old["default_node_id"] if old else None
    if default is None:
        default = previous if previous in ids else ids[0]
    changes = []
    if previous is not None and previous not in ids:
        changes.append({"outbound_id": key, "from": previous, "to": default})
    return default, changes


def save_group(db, body, key):
    default, _ = group_plan(snapshot(db), body, key)
    if key is None:
        key = db.execute(
            "INSERT INTO outbound(name,kind,default_node_id) VALUES(?,?,?)",
            (body.name, body.kind, default),
        ).lastrowid
    else:
        db.execute(
            "UPDATE outbound SET name=?,kind=?,default_node_id=? WHERE id=?",
            (body.name, body.kind, default, key),
        )
        db.execute("DELETE FROM member WHERE outbound_id=?", (key,))
    db.executemany(
        "INSERT INTO member VALUES(?,?,?)",
        [(key, n, i) for i, n in enumerate(body.node_ids, 1)],
    )
    return find(snapshot(db)["outbounds"], key)


def impact(data, body, edit=None, diff=None):
    removed = []
    groups = []
    affected = []
    routes = []
    changes = []
    if edit:
        _, changes = group_plan(data, edit, body.id)
        affected = [body.id]
    elif body.resource in ("nodes", "subscriptions"):
        if body.resource == "nodes":
            node = editable_node(data, body.id)
            removed.append({"id": body.id, "name": node["name"]})
        elif diff:
            removed = diff["removed"]
        else:
            removed = [
                {"id": n["id"], "name": n["name"]}
                for n in data["nodes"]
                if n["subscription_id"] == body.id
            ]
        ids = {n["id"] for n in removed}
        for group in data["outbounds"]:
            if ids.isdisjoint(group["node_ids"]):
                continue
            affected.append(group["id"])
            members = [n for n in group["node_ids"] if n not in ids]
            if not members:
                groups.append(group["id"])
            elif group["default_node_id"] in ids:
                changes.append(
                    {
                        "outbound_id": group["id"],
                        "from": group["default_node_id"],
                        "to": members[0],
                    }
                )
    elif body.resource == "outbounds":
        find(data["outbounds"], body.id)
        groups = [body.id]
        affected = groups
    else:
        item = find(data["inbounds"], body.id)
        if body.resource == "routes" and not item["bound"]:
            raise Problem("路由不存在", "not_found", 404)
        if item["bound"]:
            routes = [body.id]
    routes.extend(
        r["inbound_id"] for r in data["routes"] if r["target"].get("id") in groups
    )

    # Build the confirmation from this same snapshot, not the browser's old list.
    def label(resource, key):
        item = find(data[resource], key)
        source = f" · {item['source_name'] or '自建'}" if resource == "nodes" else ""
        name = "[链接已隐藏]" if "://" in item["name"] else item["name"]
        return f"{name}{source} #{key}"

    target = label("inbounds" if body.resource == "routes" else body.resource, body.id)
    action = (
        "修改节点池" if edit else "解除绑定" if body.resource == "routes" else "删除"
    )
    if diff:
        action = "同步"
    lines = [f"{action}「{target}」？"]
    if body.resource == "subscriptions":
        lines.append(f"将移除 {len(removed)} 个节点")
    for key in affected:
        lines.append(
            ("删除出站" if key in groups else "更新成员")
            + " · "
            + label("outbounds", key)
        )
    for change in changes:
        lines.append(
            f"{label('outbounds', change['outbound_id'])} 默认节点从 {label('nodes', change['from'])} 改为 {label('nodes', change['to'])}"
        )
    for key in routes:
        target = find(data["inbounds"], key)["target"]
        dest = label("outbounds", target["id"]) if "id" in target else "DIRECT"
        lines.append(f"移除路由 · {label('inbounds', key)} → {dest}")
    return {
        "summary": "\n".join(lines),
        "action": "sync_subscription"
        if diff
        else "edit_outbound"
        if edit
        else "delete_" + body.resource.removesuffix("s"),
        "removed_route_inbound_ids": routes,
        "removed_outbound_ids": groups,
        "affected_outbound_ids": affected,
        "default_changes": changes,
        "counts": {k: len(v) for k, v in diff.items()}
        if diff
        else {"added": 0, "changed": 0, "removed": len(removed), "skipped": 0},
        "nodes": diff
        or {"added": [], "changed": [], "removed": removed, "skipped": []},
    }


def apply_delete(db, body, result):
    for key in result["removed_outbound_ids"]:
        db.execute("DELETE FROM outbound WHERE id=?", (key,))
    for change in result["default_changes"]:
        db.execute(
            "UPDATE outbound SET default_node_id=? WHERE id=?",
            (change["to"], change["outbound_id"]),
        )
    if body.resource in ("nodes", "subscriptions"):
        for item in result["nodes"]["removed"]:
            db.execute("DELETE FROM member WHERE node_id=?", (item["id"],))
            db.execute("DELETE FROM node WHERE id=?", (item["id"],))
        if result["action"] == "delete_subscription":
            db.execute("DELETE FROM subscription WHERE id=?", (body.id,))
    elif body.resource == "inbounds":
        db.execute("DELETE FROM inbound WHERE id=?", (body.id,))
    elif body.resource == "routes":
        db.execute("DELETE FROM route WHERE inbound_id=?", (body.id,))
    return {
        "removed_routes": len(result["removed_route_inbound_ids"]),
        "removed_inbounds": int(body.resource == "inbounds"),
        "removed_outbounds": len(result["removed_outbound_ids"]),
        "removed_nodes": len(result["nodes"]["removed"]),
    }


class Previews:
    def __init__(self, binary):
        self.pending = {}
        self.binary = binary

    def version(self):
        try:
            info = self.binary.stat()
            return info.st_ino, info.st_mtime_ns, info.st_size
        except FileNotFoundError:
            return None

    def create(self, sid, data, body, edit=None, sync=None):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[1] > now}
        result = impact(data, body, edit, sync[0] if sync else None)
        token = secrets.token_urlsafe()
        self.pending[token] = sid, now + 600, body, result, edit, self.version(), sync
        safe_nodes = {
            kind: [
                item | {"name": "[链接已隐藏]"}
                if "://" in (item["name"] or "")
                else item
                for item in items
            ]
            for kind, items in result["nodes"].items()
        }
        return result | {"preview_token": token, "nodes": safe_nodes}

    def discard(self, token):
        self.pending.pop(token, None)

    def consume(self, sid, token, db=None):
        stale = Problem("预览已失效，请重新预览", "preview_stale", 409)
        if token not in self.pending or self.pending[token][0] != sid:
            raise stale
        _, expires, body, result, edit, version, sync = self.pending.pop(token)
        if db is None:
            return
        db.execute("BEGIN IMMEDIATE")
        if (
            expires <= time.monotonic()
            or version != self.version()
            or result != impact(snapshot(db), body, edit, sync[0] if sync else None)
        ):
            raise stale
        if edit:
            save_group(db, edit, body.id)
            return body, {"changed_outbounds": 1}
        counts = apply_delete(db, body, result)
        if sync:
            subscriptions.commit(db, body.id, sync[1])
            counts.update(result["counts"])
        return body, counts
