import asyncio
import json
import logging
import secrets
import sqlite3
import time
from collections import deque
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Literal

from argon2.exceptions import VerificationError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError

from . import mihomo, nodes, subscriptions
from .mihomo import Problem
from .runtime import Runtime
from .services import (
    Delete,
    Inbound,
    Outbound,
    Previews,
    Route,
    find,
    group_plan,
    read,
    save_group,
    save_inbound,
    save_node,
    save_route,
    snapshot,
)
from .storage import Auth, Model, Settings, Username, database, hasher, save

STATIC = Path(__file__).resolve().parent.parent / "static"
API = "/api/v1"
COOKIE = "ph_session"


class NodeBody(Model):
    yaml: str


class Selection(Model):
    node_id: int = Field(gt=0)
    generation: str | None
    inbound_ids: list[int]


class Confirm(Model):
    confirm: bool


class Login(Model):
    username: str
    password: str


class Account(Model):
    current_password: str
    username: Username | None = None
    new_password: str | None = Field(None, min_length=1)


class Patch(Model):
    health: dict | None = None
    supervisor: dict | None = None


def error(status, code, message):
    return JSONResponse(
        {"error": {"code": code, "message": message}}, status_code=status
    )


def valid_password(auth, password):
    try:
        return hasher.verify(auth.password_hash, password)
    except VerificationError:
        return False


def create_app(root: Path, config: Settings):
    root = root.resolve()
    previews = Previews(root / "bin/mihomo")

    @asynccontextmanager
    async def lifespan(app):
        if not runtime.orphan and runtime.core()["installed"] and read(root)["routes"]:
            try:
                await asyncio.to_thread(runtime.execute, "start")
            except Problem as exc:
                event(f"内核自动启动失败 · {exc.log_message}")
        try:
            yield
        finally:
            if not runtime.orphan:
                await asyncio.to_thread(runtime.stop)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    sessions = {}
    writes = asyncio.Lock()
    events = deque(maxlen=100)
    log = logging.getLogger("proxyhub.events")
    log.setLevel(logging.INFO)
    log.propagate = False
    for handler in log.handlers[:]:
        log.removeHandler(handler)
        handler.close()
    log.addHandler(
        RotatingFileHandler(
            root / "logs/app.log", maxBytes=1048576, backupCount=2, encoding="utf8"
        )
    )

    # Keep names, request bodies and raw exception text out of the event log.
    def event(message):
        now = int(time.time())
        events.appendleft({"time": now, "message": message})
        log.info("%d %s", now, message)

    runtime = Runtime(root, config.web, event)
    event("管理服务已启动")

    @app.exception_handler(Problem)
    async def problem(request, exc):
        action = {"start": "内核启动", "stop": "内核停止", "restart": "内核重启"}.get(
            request.path_params.get("action"), "操作"
        )
        if request.scope["endpoint"] is sync_preview:
            action = f"订阅 #{int(request.path_params['key'])} 同步"
        if request.scope["endpoint"] is selection:
            action = f"出站 #{int(request.path_params['key'])} 节点选择"
        event(f"{action}失败 · {exc.log_message}")
        return JSONResponse({"error": exc.error}, status_code=exc.status)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        path = request.url.path
        write = request.method not in ("GET", "HEAD")
        login = path == API + "/session" and request.method == "POST"
        if path in {
            "/login",
            "/css/style.css",
            "/icons/logo.svg",
            "/js/login.js",
            "/js/api.js",
        }:
            return await call_next(request)

        async def dispatch():
            sid = request.cookies.get(COOKIE)
            token = sessions.get(sid)
            if not login and not token:
                if path.startswith("/api/"):
                    return error(401, "unauthenticated", "请重新登录")
                return RedirectResponse("/login")
            if write:
                if request.headers.get("origin") != str(request.base_url).rstrip("/"):
                    return error(403, "forbidden", "请求来源无效")
                if not login and request.headers.get("x-csrf-token") != token:
                    return error(403, "forbidden", "请刷新页面后重试")
            request.state.sid = sid
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        if write:
            async with writes:
                return await dispatch()
        return await dispatch()

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        field = ".".join(
            str(i)
            for i in exc.errors()[0]["loc"][1:]
            if isinstance(i, int)
            or i
            in {
                "name",
                "kind",
                "listen",
                "port",
                "auth",
                "node_ids",
                "default_node_id",
                "target",
                "inbound_id",
                "yaml",
                "node_id",
                "confirm",
            }
        )
        return error(422, "invalid_input", f"请检查 {field or '输入'} 的值和格式")

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def failed(request, exc):
        event("数据保存失败")
        return error(
            500, "persistence_failed", "无法保存，请检查数据目录权限及可用空间"
        )

    @app.post(API + "/session")
    async def login(body: Login, request: Request):
        ok = await asyncio.to_thread(valid_password, config.auth, body.password)
        if not ok or body.username != config.auth.username:
            event("登录验证失败")
            return error(401, "unauthenticated", "用户名或密码错误")
        sessions.pop(request.state.sid, None)
        sid = secrets.token_urlsafe()
        sessions[sid] = secrets.token_urlsafe()
        result = JSONResponse({"username": body.username, "csrf_token": sessions[sid]})
        result.set_cookie(
            COOKIE,
            sid,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        event("管理员已登录")
        return result

    @app.get(API + "/session")
    async def session(request: Request):
        return {
            "username": config.auth.username,
            "csrf_token": sessions[request.state.sid],
        }

    @app.delete(API + "/session")
    async def logout(request: Request):
        sessions.pop(request.state.sid, None)
        previews.pending = {
            k: v for k, v in previews.pending.items() if v[0] != request.state.sid
        }
        event("管理员已退出")
        response = Response(status_code=204)
        response.delete_cookie(COOKIE)
        return response

    @app.patch(API + "/account")
    async def account(body: Account):
        nonlocal config
        runtime.stopped()
        if not body.username and not body.new_password:
            return error(422, "invalid_input", "请输入新用户名或密码")
        if not await asyncio.to_thread(
            valid_password, config.auth, body.current_password
        ):
            return error(403, "forbidden", "当前密码错误")
        digest = config.auth.password_hash
        if body.new_password:
            digest = await asyncio.to_thread(hasher.hash, body.new_password)
        auth = Auth(
            username=body.username or config.auth.username, password_hash=digest
        )
        updated = config.model_copy(update={"auth": auth})
        save(root / "settings.json", updated)
        config = updated
        sessions.clear()
        previews.pending.clear()
        event("账号已更新，全部会话已注销")
        response = Response(status_code=204)
        response.delete_cookie(COOKIE)
        return response

    @app.get(API + "/settings")
    async def settings():
        return config.public()

    @app.patch(API + "/settings")
    async def patch(body: Patch):
        nonlocal config
        runtime.stopped()
        data = config.model_dump()
        for key, values in body.model_dump(exclude_unset=True).items():
            if not values:
                return error(422, "invalid_input", "设置不能为空")
            data[key].update(values)
        try:
            updated = Settings.model_validate(data)
        except ValidationError:
            return error(422, "invalid_input", "请检查 HTTPS 地址、间隔、超时和状态码")
        save(root / "settings.json", updated)
        config = updated
        previews.pending.clear()
        event("设置已保存")
        return updated.public() | {"effective": "next_start"}

    @app.get(API + "/status")
    def status():
        return runtime.status()

    @app.get(API + "/core")
    def core():
        return runtime.core()

    @app.post(API + "/runtime/{action}")
    def operate(
        action: Literal["start", "stop", "restart"], body: Confirm | None = None
    ):
        if action == "restart" and (not body or body.confirm is not True):
            raise Problem("请确认重启")
        runtime.execute(action)
        previews.pending.clear()
        return runtime.status()

    @app.post(API + "/inbounds", status_code=201)
    def create_inbound(body: Inbound):
        return edit_inbound(None, body)

    @app.put(API + "/inbounds/{key}")
    def edit_inbound(key: int, body: Inbound):
        runtime.stopped()
        with database(root) as db:
            result = save_inbound(db, config.web, body, key)
        previews.pending.clear()
        event(f"保存入站 #{result['id']}")
        return result

    @app.post(API + "/routes", status_code=201)
    def create_route(body: Route):
        return edit_route(None, body)

    @app.put(API + "/routes/{key}")
    def edit_route(key: int, body: Route):
        runtime.stopped()
        with database(root) as db:
            result = save_route(db, body, key)
        previews.pending.clear()
        event(f"保存路由 #{body.inbound_id}")
        return result

    @app.post(API + "/subscriptions", status_code=201)
    def create_subscription(body: subscriptions.Subscription):
        return edit_subscription(None, body)

    @app.put(API + "/subscriptions/{key}")
    def edit_subscription(key: int, body: subscriptions.Subscription):
        runtime.stopped()
        with database(root) as db:
            key = subscriptions.save(db, body, key)
            result = find(snapshot(db)["subscriptions"], key)
        previews.pending.clear()
        event(f"保存订阅 #{key}")
        return result

    @app.post(API + "/subscriptions/{key}/refresh")
    async def refresh_subscription(key: int):
        with database(root) as db:
            url = subscriptions.get(db, key).url
        version = (await asyncio.to_thread(runtime.core))["version"]
        usage = await subscriptions.download(url, version, refresh=True)
        with database(root) as db:
            if not db.execute(
                "UPDATE subscription SET upload_bytes=?,download_bytes=?,total_bytes=?,expires_at=?,refreshed_at=? WHERE id=? AND url=?",
                (*usage, int(time.time()), key, url),
            ).rowcount:
                raise Problem("订阅已变化，请重新刷新", "state_conflict", 409)
            result = find(snapshot(db)["subscriptions"], key)
        event(f"刷新订阅 #{key}")
        return result

    @app.post(API + "/subscriptions/{key}/sync-preview")
    async def sync_preview(key: int, request: Request):
        runtime.stopped()
        with database(root) as db:
            source = subscriptions.get(db, key)
        binary = previews.version()
        core = await asyncio.to_thread(runtime.core)
        if not core["installed"]:
            raise Problem(core["error"], "core_unavailable", 503)
        text = await subscriptions.download(source.url, core["version"])
        checked = await asyncio.to_thread(subscriptions.candidates, root, source, text)
        if binary != previews.version():
            raise Problem("内核已变化，请重新同步", "preview_stale", 409)
        with database(root) as db:
            sync = subscriptions.diff(db, key, checked)
            result = previews.create(
                request.state.sid,
                snapshot(db),
                Delete(resource="subscriptions", id=key),
                sync=sync,
            )
        asyncio.get_running_loop().call_later(
            600, previews.discard, result["preview_token"]
        )
        event(f"订阅 #{key} 同步校验完成，跳过 {len(checked[2])} 项")
        return result

    @app.post(API + "/nodes/validate")
    def validate_node(body: NodeBody):
        runtime.stopped()
        return nodes.public(nodes.checked(root, body.yaml)) | {"valid": True}

    @app.post(API + "/nodes", status_code=201)
    def create_node(body: NodeBody):
        return edit_node(None, body)

    @app.put(API + "/nodes/{key}")
    def edit_node(key: int, body: NodeBody):
        runtime.stopped()
        node = nodes.checked(root, body.yaml)
        with database(root) as db:
            result = save_node(db, node, key)
        previews.pending.clear()
        event(f"保存自建节点 #{result['id']}")
        return result

    @app.get(API + "/nodes")
    def list_nodes(
        name: str = "", source: str = "", protocol: str = "", health: str = ""
    ):
        items = [
            n
            for n in read(root)["nodes"]
            if name.casefold() in n["name"].casefold()
            and (
                not source
                or source in (str(n["subscription_id"]), n["source_name"] or "custom")
            )
            and (not protocol or n["type"] == protocol)
            and (not health or n["health"] == health)
        ]
        return {"items": items}

    @app.get(API + "/nodes/{key}")
    def node_detail(key: int, include_yaml: bool = False):
        with database(root) as db:
            db.execute("BEGIN")
            item = find(snapshot(db)["nodes"], key)
            if include_yaml and item["subscription_id"] is None:
                params = db.execute(
                    "SELECT params_json FROM node WHERE id=?", (key,)
                ).fetchone()[0]
                item["yaml"] = nodes.dump({"name": item["name"], **json.loads(params)})
            return item

    @app.post(API + "/outbounds", status_code=201)
    def create_group(request: Request, body: Outbound):
        return edit_group(request, None, body)

    @app.put(API + "/outbounds/{key}")
    def edit_group(request: Request, key: int, body: Outbound):
        runtime.stopped()
        with database(root) as db:
            data = snapshot(db)
            _, changes = group_plan(data, body, key)
            if changes:
                return previews.create(
                    request.state.sid, data, Delete(resource="outbounds", id=key), body
                )
            result = save_group(db, body, key)
        previews.pending.clear()
        event(f"保存手动出站 #{result['id']}")
        return result

    @app.put(API + "/outbounds/{key}/selection")
    def selection(key: int, body: Selection):
        group = find(read(root)["outbounds"], key)
        if (
            body.generation != runtime.generation
            or body.inbound_ids != group["inbound_ids"]
        ):
            raise Problem(
                "运行状态或绑定入站已变化，请重新查询后再选择", "state_conflict", 409
            )
        node = body.node_id
        if group["kind"] != "manual" or node not in group["node_ids"]:
            raise Problem("请从手动出站的节点池中选择")
        applied = bool(runtime.running and group["inbound_ids"])
        if applied:
            if not runtime.alive():
                raise Problem("内核进程不可用", "core_unavailable", 503)
            mihomo.switch(runtime.control_args, group, node)
        current = node if applied else None
        try:
            with database(root) as db:
                db.execute(
                    "UPDATE outbound SET default_node_id=? WHERE id=?", (node, key)
                )
        except sqlite3.Error:
            raise Problem(
                "已切换，默认节点保存失败" if applied else "默认节点保存失败",
                "persistence_failed",
                500,
                applied=applied,
                persisted=False,
                current_node_id=current,
                default_node_id=group["default_node_id"],
            ) from None
        previews.pending.clear()
        event(f"出站 #{key} 已{'切换至' if applied else '设置默认'}节点 #{node}")
        return {
            "current_node_id": current,
            "default_node_id": node,
            "applied": applied,
            "persisted": True,
        }

    @app.post(API + "/deletions/preview")
    def preview(request: Request, body: Delete):
        runtime.stopped()
        return previews.create(request.state.sid, read(root), body)

    @app.post(API + "/previews/{token}/confirm")
    def confirm(request: Request, token: str):
        runtime.stopped()
        with database(root) as db:
            body, result = previews.consume(request.state.sid, token, db)
        previews.pending.clear()
        if "added" in result:
            event(
                f"同步订阅 #{body.id} · 新增 {result['added']}，修改 {result['changed']}，删除 {result['removed']}，跳过 {result['skipped']}"
            )
        elif "changed_outbounds" in result:
            event(f"更新出站 #{body.id} 的成员和默认节点")
        else:
            name = {
                "subscriptions": "订阅",
                "inbounds": "入站",
                "nodes": "节点",
                "outbounds": "出站",
                "routes": "路由",
            }[body.resource]
            event(
                f"删除{name} #{body.id} · 共删除出站 {result['removed_outbounds']} 个，解除路由 {result['removed_routes']} 条"
            )
        return result

    @app.delete(API + "/previews/{token}", status_code=204)
    def cancel(request: Request, token: str):
        previews.consume(request.state.sid, token)
        return Response(status_code=204)

    @app.get(API + "/{resource}/{key:int}")
    def detail(
        resource: Literal["inbounds", "routes", "outbounds", "subscriptions"], key: int
    ):
        return find(
            (runtime.status() if resource == "outbounds" else read(root))[resource],
            key,
            "inbound_id" if resource == "routes" else "id",
        )

    @app.get(API + "/events")
    async def recent(limit: int = 20):
        return {"items": list(events)[: max(0, limit)]}

    @app.get(API + "/{resource}")
    def listing(resource: Literal["inbounds", "routes", "outbounds", "subscriptions"]):
        return {
            "items": (runtime.status() if resource == "outbounds" else read(root))[
                resource
            ]
        }

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/login")
    async def login_page():
        return FileResponse(
            STATIC / "login.html", headers={"Cache-Control": "no-store"}
        )

    for folder in ("css", "js", "icons"):
        app.mount("/" + folder, StaticFiles(directory=STATIC / folder))
    return app
