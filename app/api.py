import asyncio
import logging
import secrets
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

from argon2.exceptions import VerificationError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError

from .storage import Auth, Model, Settings, Username, hasher, save

STATIC = Path(__file__).resolve().parent.parent / "static"
API = "/api/v1"
COOKIE = "ph_session"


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
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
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

    # Only fixed event descriptions reach disk, never request bodies or exception text.
    def event(message):
        now = int(time.time())
        events.appendleft({"time": now, "message": message})
        log.info("%d %s", now, message)

    event("管理服务已启动")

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
        return error(422, "invalid_input", "请检查输入的字段和格式")

    @app.exception_handler(OSError)
    async def failed(request, exc):
        event("设置保存失败")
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
        event("管理员已退出")
        response = Response(status_code=204)
        response.delete_cookie(COOKIE)
        return response

    @app.patch(API + "/account")
    async def account(body: Account):
        nonlocal config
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
        event("系统设置已保存")
        return updated.public() | {"effective": "next_start"}

    @app.get(API + "/status")
    async def status():
        return {
            "management": "stopped",
            "process": "stopped",
            "operation": None,
            "generation": None,
            "control": None,
            "last_error": None,
            "inbounds": [],
            "outbounds": [],
            "nodes": [],
        }

    @app.get(API + "/events")
    async def recent(limit: int = 20):
        return {"items": list(events)[: max(0, limit)]}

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
