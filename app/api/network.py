import asyncio
import secrets
from copy import deepcopy
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import Field, ValidationError

from ..models import Model, Problem
from ..services.inbound import inbound
from ..services.views import ref, snapshot

router = APIRouter()


class Inbound(Model):
    name: str | None = None
    port: int | None = Field(default=None, ge=1, le=9999)
    protocol: str | None = None
    options: dict | None = None


class Route(Model):
    outbound_id: int | None


class Impact(Model):
    path: str
    method: str
    body: dict = {}


def require(items, key):
    if key not in items:
        raise Problem("对象不存在，请刷新", 404, "not_found")
    return items[key]


def protect(refs, kind, message):
    if refs:
        raise Problem(
            message, 409, "referenced", references=[dict(type=kind, **ref(o)) for o in refs]
        )


def validate(model, data):
    try:
        return model.model_validate(data)
    except ValidationError:
        raise Problem("字段缺失、类型或取值无效") from None


def plan(h, method, path, body):
    new = deepcopy(h.net)
    parts = path.strip("/").split("/")
    kind = parts[0]
    create = len(parts) == 1 and method == "POST"
    key = (
        new.next_id(h.db, kind)
        if create and kind == "inbounds"
        else int(parts[1])
        if len(parts) > 1 and parts[1].isdigit()
        else None
    )
    if kind not in ("inbounds", "routes") or not key or len(parts) > 2:
        raise Problem("不支持的操作", 404, "not_found")
    item = {} if create else require(new.ins, key)
    old = item.get("outbound_id")
    if kind == "routes" and method == "PUT":
        oid = validate(Route, body).outbound_id
        if oid is not None:
            require(new.outs, oid)
        item["outbound_id"] = oid
    elif kind == "inbounds" and (create or method == "PATCH"):
        inbound(h, new, key, validate(Inbound, body))
    elif kind == "inbounds" and method == "DELETE" and not body:
        protect([new.outs[old]] if old else [], "outbound", "请先到路由页解绑")
        del new.ins[key]
    else:
        raise Problem("不支持的操作", 404, "not_found")
    keys = {old, new.ins.get(key, {}).get("outbound_id")} - {None}
    affected = dict(
        outbounds=[ref(new.outs[k]) for k in keys],
        inbounds=[ref(i) for i in h.net.ins.values() if i["outbound_id"] in keys or i["id"] == key],
    )
    return new, kind, key, affected


def confirm(h, request, method, path, body, issue=False):
    stamp = (h.sessions.get(request), method, path, body, h.revision, h.rt.epoch)
    if issue:
        token = secrets.token_urlsafe(24)
        h.confirmations = {k: v for k, v in h.confirmations.items() if v[0] > monotonic()}
        h.confirmations[token] = (monotonic() + 180, stamp)
        return token
    expires, saved = h.confirmations.pop(request.headers.get("x-confirmation"), (0, None))
    if saved != stamp or expires <= monotonic():
        raise Problem("确认已过期，请刷新后重选", 409, "stale_confirmation")


@router.post("/impact")
async def impact(request: Request, body: Impact):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if body.path == "/service/stop" and body.method == "POST" and not body.body:
            affected = dict(inbounds=[ref(i) for i in snapshot(h)["inbounds"] if i["listening"]])
            message = "关闭全部用户入站，保留管理服务、Provider 和节点检测。"
        else:
            _, _, _, affected = plan(h, body.method, body.path, body.body)
            message = "保存后可能中断相关出站的连接。"
        return dict(
            confirmation=confirm(h, request, body.method, body.path, body.body, True),
            affected=affected,
            message=message,
        )


@router.get("/dashboard")
async def dashboard(request: Request):
    h = request.app.state.hub
    async with h.lock:
        await h.rt.observe()
        return snapshot(h)


@router.get("/inbounds")
@router.get("/routes")
@router.get("/outbounds")
async def listing(request: Request):
    result = await dashboard(request)
    kind = request.url.path.split("/")[-1]
    return dict(revision=result["revision"], items=result[kind])


@router.get("/inbounds/{key}")
@router.get("/outbounds/{key}")
async def detail(request: Request, key: int):
    result = await dashboard(request)
    return require({i["id"]: i for i in result[request.url.path.split("/")[-2]]}, key)


@router.post("/inbounds", status_code=201)
@router.patch("/inbounds/{key}")
@router.delete("/inbounds/{key}")
@router.put("/routes/{key}")
async def change(request: Request, body: dict = {}):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, request.method != "POST")
        path = request.url.path.removeprefix("/api")
        new, kind, key, affected = plan(h, request.method, path, body)
        changed = await h.rt.apply(new)
        h.events.write(
            "system",
            f"入站 #{key} " + ("路由已更新" if kind == "routes" else "配置已更新"),
            inbound_id=key,
        )
        data = snapshot(h)
        item = next((x for x in data[kind] if x.get("inbound", x)["id"] == key), None)
        return dict(
            status="success",
            revision=h.revision,
            id=key,
            item=item,
            affected=affected,
            changed=changed,
        )


def task(h, work, total, items):
    tid = secrets.token_urlsafe(16)
    data = dict(
        id=tid, status="queued", stage="排队", total=total, completed=0, items=items, result=None
    )

    async def run():
        data.update(status="running", stage="执行中")
        try:
            result = await work(data)
        except Problem as e:
            result = e.body
        except Exception:
            result = dict(status="failed", message="任务执行失败，请刷新核实状态")
        data.update(status=result["status"], stage="结束", completed=total, result=result)

    for k, (_, job) in list(h.tasks.items()):
        if len(h.tasks) >= 100 and job.done():
            del h.tasks[k]
    h.tasks[tid] = (data, asyncio.create_task(run()))
    return {"task_id": tid}


@router.post("/service/{action}", status_code=202)
async def service(request: Request, action: Literal["start", "stop"], body: Model = Model()):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if action == "stop":
            confirm(h, request, "POST", "/service/stop", {})
        epoch = h.rt.epoch, h.revision

        async def work(data):
            async with h.lock:
                if (h.rt.epoch, h.revision) != epoch:
                    raise Problem("状态已变化，请刷新后重选", 409, "stale_confirmation")
                return await h.rt.service(action == "start")

        return task(h, work, 1, [])


@router.get("/tasks/{tid}")
async def progress(request: Request, tid: str):
    return require(request.app.state.hub.tasks, tid)[0]
