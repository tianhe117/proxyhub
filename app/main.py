import argparse
import asyncio
import os
import secrets
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .api import network, system
from .auth import Sessions
from .config import directory
from .database import Network, database
from .logs import Events
from .models import Problem
from .runtime.control import Runtime
from .services.checks import Checks

BASE = Path(__file__).parent
PAGES = {
    "dashboard": ("仪表盘", "home"),
    "subscriptions": ("订阅", "subscription"),
    "nodes": ("节点", "nodes"),
    "inbounds": ("入站", "input"),
    "outbounds": ("出站", "output"),
    "routes": ("路由", "route"),
    "logs": ("日志", "clock"),
    "settings": ("设置", "settings"),
}


class Hub:
    def __init__(self, root, config, db, username, encoded, health):
        self.root, self.config, self.db = root, config, db
        self.username, self.encoded, self.health = username, encoded, health
        self.sessions = Sessions()
        self.events = Events(root / "logs")
        self.lock = asyncio.Lock()
        self.revision = secrets.randbits(44)
        self.server = None
        self.exiting = False
        self.core_task = None
        self.core = dict(managed=True, installed=False, version=None, previous_version=None)
        self.results = {}
        self.checks = Checks(self)
        self.net = Network(db)
        if any(i["port"] == config.web.port for i in self.net.ins.values()):
            raise RuntimeError("Web 端口与已保存入站冲突")
        self.rt = Runtime(self)
        self.fetching = set()
        self.tasks = {}
        self.confirmations = {}

    def check(self, request, version=True):
        if self.exiting:
            raise Problem("程序正在退出", 503, "exiting")
        if not self.sessions.get(request):
            raise Problem("请重新登录", 401, "unauthorized")
        if version and request.headers.get("if-match", "").strip('"') != str(self.revision):
            raise Problem("配置已变化，请刷新后重试", 409, "stale_revision")


def create_app(hub):
    @asynccontextmanager
    async def lifespan(app):
        await hub.rt.open()
        hub.checks.worker = asyncio.create_task(hub.checks.run())
        hub.events.write("system", "管理服务已启动")
        try:
            yield
        finally:
            # Cancel probes and network downloads, never interrupt a commit or core swap.
            for data, job in hub.tasks.values():
                if data["kind"] == "checks" or data["stage"] in ("下载", "刷新"):
                    job.cancel()
            await hub.checks.close()
            await asyncio.gather(*(job for _, job in hub.tasks.values()), return_exceptions=True)
            await hub.rt.close()
            hub.sessions.tokens.clear()
            hub.events.write("system", "管理服务已退出")

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub = hub
    app.mount("/static", StaticFiles(directory=BASE / "static"))
    templates = Jinja2Templates(directory=BASE / "templates")

    @app.middleware("http")
    async def protect(request: Request, call_next):
        path = request.url.path
        csrf = hub.sessions.get(request)
        if path.startswith("/api/"):
            if hub.exiting:
                return JSONResponse({"message": "程序正在退出", "code": "exiting"}, 503)
            login = path == "/api/login"
            if not login and not csrf:
                return JSONResponse({"message": "请重新登录", "code": "unauthorized"}, 401)
            if request.method not in ("GET", "HEAD"):
                if login:
                    media_type = request.headers.get("content-type", "").partition(";")[0]
                    if media_type.strip().lower() != "application/json":
                        return JSONResponse(
                            {"message": "登录请求仅支持 JSON", "code": "unsupported_media_type"},
                            415,
                        )
                elif request.headers.get("x-csrf-token") != csrf:
                    return JSONResponse(
                        {"message": "防伪校验失败，请刷新", "code": "forbidden"}, 403
                    )
        try:
            response = await call_next(request)
        except Exception:
            hub.events.write("system", "管理请求处理失败", True)
            response = JSONResponse(
                {"status": "failed", "message": "请求处理失败，请刷新核实状态"}, 500
            )
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if path.startswith("/api/") and response.status_code < 300:
            response.headers.setdefault("ETag", f'"{hub.revision}"')
        return response

    @app.exception_handler(Problem)
    async def problem(request, exc):
        if exc.status != 401:
            hub.events.write("validation", f"操作未完成（{exc.body['code']}）", True)
        return JSONResponse(exc.body, exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        field = exc.errors()[0]["loc"][-1]
        messages = {
            "timeout": "超时须为 1～30 秒",
            "url": "请输入有效的 HTTPS 地址",
            "port": "端口须为 1～9999 的整数",
            "name": "请输入名称",
        }
        return await problem(
            request,
            Problem(
                messages.get(field, "字段缺失、类型或取值无效"),
                field=field if field in messages else None,
            ),
        )

    app.include_router(network.router, prefix="/api")
    app.include_router(system.router, prefix="/api")

    @app.get("/")
    async def index(request: Request):
        return RedirectResponse("/dashboard" if hub.sessions.get(request) else "/login", 303)

    @app.get("/{page}")
    async def screen(page: str, request: Request):
        if page != "login":
            if not hub.sessions.get(request):
                return RedirectResponse("/login", 303)
            if page not in PAGES:
                raise Problem("页面不存在", 404, "not_found")
        return templates.TemplateResponse(
            request=request,
            name="page.html",
            context={
                "page": page,
                "pages": PAGES,
                "username": hub.username,
                "title": PAGES[page][0] if page in PAGES else "登录",
            },
        )

    return app


@contextmanager
def application(root):
    root = Path(root).resolve()
    with directory(root) as config, database(root) as data:
        yield create_app(Hub(root, config, *data))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        with application(args.data_dir) as app:
            web = app.state.hub.config.web
            config = uvicorn.Config(
                app, host=web.host, port=web.port, access_log=False, proxy_headers=False
            )
            server = uvicorn.Server(config)
            app.state.hub.server = server
            server.run()
    except (RuntimeError, OSError) as exc:
        parser.exit(1, f"无法启动 ProxyHub，{exc}\n")


if __name__ == "__main__":
    main()
