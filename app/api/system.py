import asyncio
import json

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import PlainTextResponse

from ..auth import hasher, matches
from ..models import Account, Health, Login, Problem
from ..services.auto import INTERVAL

router = APIRouter()


@router.post("/login")
async def login(body: Login, request: Request, response: Response):
    h = request.app.state.hub
    async with h.lock:
        valid = await asyncio.to_thread(matches, h.encoded, body.password)
        if not valid or body.username != h.username:
            h.events.write("system", "登录失败，账号或密码错误", True)
            raise Problem("账号或密码错误", 401, "invalid_login")
        h.events.write("system", "管理员登录")
        return dict(username=h.username, csrf_token=h.sessions.issue(request, response))


@router.get("/session")
async def session(request: Request):
    h = request.app.state.hub
    return dict(username=h.username, csrf_token=h.sessions.get(request), revision=h.revision)


@router.post("/logout")
async def logout(request: Request, response: Response):
    h = request.app.state.hub
    h.sessions.revoke(request, response)
    h.events.write("system", "管理员退出")
    return dict(status="success")


@router.put("/account")
async def account(body: Account, request: Request, response: Response):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if body.new_password != body.confirm_password:
            raise Problem("两次密码不一致")
        if not await asyncio.to_thread(matches, h.encoded, body.current_password):
            raise Problem("当前密码不正确")
        encoded = await asyncio.to_thread(hasher.hash, body.new_password)
        h.check(request, False)
        username = body.username.strip()
        with h.db:
            h.db.execute("UPDATE admin SET username=?, password_hash=?", (username, encoded))
        h.username, h.encoded = username, encoded
        h.sessions.tokens.clear()
        h.sessions.revoke(request, response)
        h.events.write("system", "管理员账号已更新，全部会话已失效")
        return dict(status="success", login_required=True)


@router.get("/core")
async def core(request: Request):
    h = request.app.state.hub
    actions = ["upgrade"] if h.core["installed"] else ["install"]
    if h.core["previous_version"]:
        actions.append("downgrade")
    return dict(**h.core, task_id=h.core_task, actions=[] if h.core_task else actions)


@router.get("/settings")
async def settings(request: Request):
    h = request.app.state.hub
    return dict(
        revision=h.revision,
        online=True,
        can_exit=h.server is not None,
        web=h.config.web,
        supervisor_interval=h.config.supervisor.interval,
        auto_interval=INTERVAL,
        health=h.health,
        defaults=Health(),
        core=await core(request),
        username=h.username,
    )


@router.put("/settings/health")
async def health(body: Health, request: Request):
    h = request.app.state.hub
    if body.model_fields_set != set(Health.model_fields):
        raise Problem("请完整填写八项检测参数")
    async with h.lock:
        h.check(request)
        with h.db:
            h.db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (body.model_dump_json(),))
        reset = []
        cleared = 0
        if h.health.basis() != body.basis():
            cleared = len(h.results)
            reset = h.checks.invalidate(h.net.nodes)
            h.checks.version += 1
        h.health = body
        async with h.checks.limit:
            h.checks.limit.notify_all()
        h.revision += 1
        h.events.write("system", f"检测设置已保存，清除 {cleared} 项结果")
        return dict(
            status="success",
            health=body,
            revision=h.revision,
            cleared=cleared,
            reset_outbound_ids=reset,
        )


@router.get("/logs")
async def logs(
    request: Request,
    type: str = "",
    q: str = "",
    before_id: int | None = None,
    limit: int = Query(100, ge=1, le=1000),
):
    h = request.app.state.hub
    return dict(
        revision=h.revision, **await asyncio.to_thread(h.events.search, type, q, before_id, limit)
    )


@router.get("/logs/download")
async def download(request: Request):
    events = request.app.state.hub.events

    def render():
        return "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events.read())

    return PlainTextResponse(
        await asyncio.to_thread(render),
        headers={"Content-Disposition": 'attachment; filename="proxyhub.log"'},
    )
