import asyncio
import secrets
from copy import deepcopy
from time import monotonic
from typing import Literal

import yaml
from fastapi import APIRouter, Request
from pydantic import Field, ValidationError

from ..models import Model, Problem
from ..services import nodes, outbound
from ..services.checks import Check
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
        if create and kind in ("inbounds", "outbounds")
        else int(parts[1])
        if len(parts) > 1 and parts[1].isdigit()
        else None
    )
    if kind == "outbounds" and key and len(parts) <= 3:
        try:
            outbound.configure(new, key, method, parts[2] if len(parts) == 3 else "", body)
        except ValidationError:
            raise Problem("请检查出站名称、类型和成员参数") from None
        affected = dict(inbounds=[ref(i) for i in new.bindings(key)])
        if outbound.selection(h.net, new, key, path):
            affected.update(
                target=ref(new.nodes[new.outs[key]["default_node_id"]]), running=key in h.rt.live
            )
        return new, kind, key, affected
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
    actual = tuple((k, inst.alive, inst.current, inst.unknown) for k, inst in h.rt.live.items())
    stamp = (h.sessions.get(request), method, path, body, h.revision, h.rt.epoch, actual)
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
        await h.rt.observe()
        if body.path == "/service/stop" and body.method == "POST" and not body.body:
            affected = dict(inbounds=[ref(i) for i in snapshot(h)["inbounds"] if i["listening"]])
            message = "关闭全部用户入站，保留管理服务、Provider 和节点检测。"
        else:
            _, _, _, affected = plan(h, body.method, body.path, body.body)
            message = "保存后可能中断相关出站的连接。"
            if "target" in affected:
                message = (
                    "将断开以下入站的旧连接。"
                    if affected["running"]
                    else "未运行，仅保存默认选择。"
                )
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


@router.post("/outbounds", status_code=201)
@router.patch("/outbounds/{key}")
@router.delete("/outbounds/{key}")
@router.put("/outbounds/{key}/members")
@router.post("/outbounds/{key}/move")
@router.put("/outbounds/{key}/selection")
@router.post("/inbounds", status_code=201)
@router.patch("/inbounds/{key}")
@router.delete("/inbounds/{key}")
@router.put("/routes/{key}")
async def change(request: Request, body: dict = {}):
    h = request.app.state.hub
    async with h.lock:
        path = request.url.path.removeprefix("/api")
        h.check(request, False)
        confirmed = request.headers.get("x-confirmation")
        if confirmed:
            await h.rt.observe()
            confirm(h, request, request.method, path, body)
        h.check(request, request.method != "POST" or path.endswith("/move"))
        new, kind, key, affected = plan(h, request.method, path, body)
        if kind == "outbounds" and outbound.selection(h.net, new, key, path) and key in h.rt.live:
            if not confirmed:
                raise Problem("请先确认切换范围", 409, "stale_confirmation")
            return await outbound.switch(h, new, key)
        changed = await h.rt.apply(new)
        h.events.write(
            "system",
            ("出站" if kind == "outbounds" else "入站")
            + f" #{key} "
            + ("路由已更新" if kind == "routes" else "配置已更新"),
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


class NodeInput(Model):
    text: str = Field(alias="yaml", min_length=1)


@router.get("/nodes")
async def nodes_list(request: Request):
    data = await dashboard(request)
    return dict(
        revision=data["revision"],
        items=[dict(source_id="self", source_name="自建", nodes=data["nodes"])],
    )


@router.get("/nodes/{key}")
async def node_info(request: Request, key: int):
    return require({n["id"]: n for n in (await dashboard(request))["nodes"]}, key)


@router.get("/nodes/{key}/yaml")
async def node_yaml(request: Request, key: int):
    h = request.app.state.hub
    return dict(
        revision=h.revision,
        yaml=yaml.safe_dump(
            require(h.net.nodes, key)["params"], allow_unicode=True, sort_keys=False
        ),
    )


@router.post("/nodes/validate")
@router.post("/nodes", status_code=201)
@router.put("/nodes/{key}")
async def node_save(request: Request, body: NodeInput):
    h = request.app.state.hub
    key = None
    if request.method == "PUT":
        try:
            key = int(request.path_params["key"])
        except ValueError:
            raise Problem("节点编号无效") from None
    node = await asyncio.to_thread(nodes.parse, body.text)
    async with h.lock:
        h.check(request, request.method == "PUT")
        if key is not None:
            require(h.net.nodes, key)
        await h.rt.validate_node(node)
        if request.url.path.endswith("/validate"):
            h.events.write("validation", "自建节点校验通过")
            return dict(status="success")
        new = deepcopy(h.net)
        key = key or new.next_id(h.db, "nodes")
        new.nodes[key] = dict(id=key, **node)
        changed = await h.rt.apply(new)
        if changed:
            h.results.pop(key, None)
        h.events.write("instance", f"自建节点 #{key} 已保存", node_id=key)
        return dict(
            id=key,
            revision=h.revision,
            status="success",
            changed=changed,
            item=next(n for n in snapshot(h)["nodes"] if n["id"] == key),
        )


@router.delete("/nodes/{key}")
async def node_delete(request: Request, key: int, body: Model = Model()):
    h = request.app.state.hub
    async with h.lock:
        h.check(request)
        new = deepcopy(h.net)
        require(new.nodes, key)
        protect(
            [o for o in new.outs.values() if key in o["node_ids"]], "outbound", "请先从出站移除成员"
        )
        del new.nodes[key]
        await h.rt.apply(new)
        h.results.pop(key, None)
        h.events.write("instance", f"自建节点 #{key} 已删除", node_id=key)
        return dict(status="success", revision=h.revision)


@router.post("/checks", status_code=202)
async def checks(request: Request, body: Check):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if not h.core["installed"] or 0 not in h.rt.live or not h.rt.live[0].alive:
            raise Problem("自建 Provider 不可用，请检查内核和节点", 503, "no_provider")
        ids = body.resolve(h.net)
        return task(h, h.checks.batch, len(ids), [dict(node_id=k, status="queued") for k in ids])
