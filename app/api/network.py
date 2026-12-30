import asyncio
import secrets
from copy import deepcopy
from time import monotonic
from typing import Literal

import yaml
from fastapi import APIRouter, Request
from pydantic import Field, ValidationError, field_validator

from ..models import Model, Problem
from ..runtime import core
from ..services import nodes, outbound, subscriptions
from ..services.checks import Check
from ..services.inbound import inbound
from ..services.views import ref, snapshot, subscription_view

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


def stamp_for(h, request, method, path, body):
    actual = tuple((k, inst.alive, inst.current, inst.unknown) for k, inst in h.rt.live.items())
    return (h.sessions.get(request), method, path, body, h.revision, h.rt.epoch, actual)


def confirm(h, request, method, path, body, issue=False, info=None):
    stamp = stamp_for(h, request, method, path, body)
    if issue:
        token = secrets.token_urlsafe(24)
        h.confirmations = {k: v for k, v in h.confirmations.items() if v[0] > monotonic()}
        h.confirmations[token] = (monotonic() + 180, stamp, info)
        return token
    expires, saved, info = h.confirmations.pop(
        request.headers.get("x-confirmation"), (0, None, None)
    )
    if saved != stamp or expires <= monotonic():
        raise Problem("确认已过期，请刷新后重选", 409, "stale_confirmation")
    return info


@router.post("/impact")
async def impact(request: Request, body: Impact):
    h = request.app.state.hub
    info = None
    if body.method == "POST" and body.path in {"/core/" + k for k in core.ACTIONS}:
        action = body.path.split("/")[-1]
        before = h.core.copy()
        try:
            info = await core.resolve(h, action, body.body)
        except Problem as exc:
            h.events.write("core", core.ACTIONS[action] + " · " + str(exc), True)
            raise
    async with h.lock:
        h.check(request, False)
        if body.path == "/system/exit" and body.method == "POST" and not body.body:
            if h.server is None:
                raise Problem("当前管理进程不支持从页面退出", 503, "unsupported")
            return dict(
                confirmation=confirm(h, request, "POST", body.path, {}, True),
                affected=dict(inbounds=[]),
                message="全部代理连接将中断，所有内核和管理程序将退出。已保存的配置会保留。再次启动时默认开启服务，所有用户需重新登录。",
            )
        await h.rt.observe()
        if info:
            if before != h.core or (h.rt.binary.parent / ".rollback").exists():
                raise Problem("内核状态已变化或需恢复，请检查后重试")
            affected = dict(
                inbounds=[ref(i) for i in snapshot(h)["inbounds"] if i["listening"]],
                target_version=info[0],
            )
            message = f"当前 {before['version'] or '未安装'}，将{core.ACTIONS[action]}至 {info[0]}。所有 Gateway 和 Provider 的连接将中断，按原服务开关恢复。业务数据保持不变。"
        elif (
            body.path in ("/service/stop", "/service/disconnect-all", "/service/restart-all")
            and body.method == "POST"
            and not body.body
        ):
            affected = dict(inbounds=[ref(i) for i in snapshot(h)["inbounds"] if i["listening"]])
            message = "关闭全部用户入站，保留管理服务、Provider 和节点检测。"
            if body.path.endswith("restart-all"):
                message = "所有 Gateway 和 Provider 的连接将中断，保留会话和内部端口。" + (
                    "按默认或保底节点重新启动。"
                    if h.rt.enabled
                    else "当前已停服，仅重启 Provider。"
                )
            if body.path.endswith("disconnect-all"):
                affected["outbounds"] = [ref(h.net.outs[k]) for k in h.rt.live if k > 0]
                message = "断开全部运行中 Gateway 的已有连接，保留监听和出口，客户端可立即重连。"
        else:
            new, kind, key, affected = plan(h, body.method, body.path, body.body)
            message = "保存后可能中断相关出站的连接。"
            if kind == "outbounds" and body.method == "PATCH":
                message = (
                    "转换类型将重启运行中的 Gateway。启动失败会保留新类型并关闭关联入站。"
                    if new.outs[key]["type"] != h.net.outs[key]["type"]
                    else "仅改名称不会中断连接。"
                )
            if "target" in affected:
                message = (
                    "将断开以下入站的旧连接。"
                    if affected["running"]
                    else "未运行，仅保存默认选择。"
                )
        return dict(
            confirmation=confirm(h, request, body.method, body.path, body.body, True, info),
            affected=affected,
            message=message,
        )


@router.get("/dashboard")
async def dashboard(request: Request):
    h = request.app.state.hub
    async with h.lock:
        await h.rt.observe()
        return snapshot(h)


@router.get("/subscriptions")
@router.get("/inbounds")
@router.get("/routes")
@router.get("/outbounds")
async def listing(request: Request):
    result = await dashboard(request)
    kind = request.url.path.split("/")[-1]
    return dict(revision=result["revision"], items=result[kind])


@router.get("/subscriptions/{key}")
async def subscription_detail(request: Request, key: int):
    h = request.app.state.hub
    async with h.lock:
        await h.rt.observe()
        item = require(h.net.subscriptions, key)
        return dict(subscription_view(h, item), note=item["note"])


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
        convert = (
            kind == "outbounds"
            and request.method == "PATCH"
            and h.net.outs[key]["type"] != new.outs[key]["type"]
        )
        changed = await h.rt.convert(new, key) if convert else await h.rt.apply(new)
        h.events.write(
            "system",
            ("出站" if kind == "outbounds" else "入站")
            + f" #{key} "
            + ("路由已更新" if kind == "routes" else "配置已更新"),
        )
        data = snapshot(h)
        item = next((x for x in data[kind] if x.get("inbound", x)["id"] == key), None)
        if convert and changed and key not in h.rt.live:
            return dict(
                status="partial",
                saved=True,
                revision=h.revision,
                item=item,
                id=key,
                listening=False,
                changed=changed,
                message=f"已保存 {item['type']}，关联入站已关闭。{item['reason']}",
            )
        return dict(
            status="success",
            revision=h.revision,
            id=key,
            item=item,
            affected=affected,
            changed=changed,
        )


@router.post("/system/exit", status_code=202)
async def exit_program(request: Request, body: Model = Model()):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        confirm(h, request, "POST", "/system/exit", {})
        h.events.write("system", "管理员确认退出程序")
        h.exiting = True
        # Uvicorn drains the current response before running lifespan cleanup.
        h.server.should_exit = True
        return dict(status="exiting")


def task(h, work, total, items, *, kind=None):
    tid = secrets.token_urlsafe(16)
    data = dict(
        id=tid,
        kind=kind,
        status="queued",
        stage="排队",
        total=total,
        completed=0,
        items=items,
        result=None,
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


@router.post("/core/{action}", status_code=202)
async def core_change(
    request: Request, action: Literal["install", "upgrade", "downgrade"], body: dict = {}
):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if h.core_task:
            raise Problem("已有内核任务正在执行", 409, "busy")
        args = h, request, "POST", "/core/" + action, body
        info = confirm(*args)
        stamp = stamp_for(*args)

        def validate():
            h.check(request, False)
            if stamp != stamp_for(*args):
                raise Problem("影响范围已变化，请重新确认", 409, "stale_confirmation")

        async def work(data):
            try:
                return await core.change(h, action, info, data, validate)
            finally:
                h.core_task = None

        job = task(h, work, 1, [])
        h.core_task = job["task_id"]
        return job


@router.post("/service/{action}", status_code=202)
async def service(
    request: Request,
    action: Literal["start", "stop", "disconnect-all", "restart-all"],
    body: Model = Model(),
):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if action != "start":
            confirm(h, request, "POST", "/service/" + action, {})
        stamp = stamp_for(h, request, "POST", action, {})

        async def work(data):
            async with h.lock:
                h.check(request, False)
                if stamp_for(h, request, "POST", action, {}) != stamp:
                    raise Problem("状态已变化，请刷新后重选", 409, "stale_confirmation")
                if action == "restart-all":
                    return await h.rt.restart(data)
                if action == "disconnect-all":
                    return await h.rt.disconnect()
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
        items=[
            dict(
                source_id=sid,
                source_name=name,
                nodes=[n for n in data["nodes"] if n["source_id"] == sid],
            )
            for sid, name in [
                ("self", "自建"),
                *((s["id"], s["name"]) for s in data["subscriptions"]),
            ]
        ],
    )


@router.get("/nodes/{key}")
async def node_info(request: Request, key: int):
    return require({n["id"]: n for n in (await dashboard(request))["nodes"]}, key)


def editable(net, key):
    node = require(net.nodes, key)
    if node.get("subscription_id"):
        raise Problem("订阅节点只读，请到订阅页同步", 409, "read_only")
    return node


@router.get("/nodes/{key}/yaml")
async def node_yaml(request: Request, key: int):
    h = request.app.state.hub
    return dict(
        revision=h.revision,
        yaml=yaml.safe_dump(editable(h.net, key)["params"], allow_unicode=True, sort_keys=False),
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
            editable(h.net, key)
        await h.rt.validate_node(node)
        if request.url.path.endswith("/validate"):
            h.events.write("validation", "自建节点校验通过")
            return dict(status="success")
        new = deepcopy(h.net)
        key = key or new.next_id(h.db, "nodes")
        new.nodes[key] = dict(id=key, subscription_id=None, **node)
        changed = await h.rt.apply(new)
        if changed:
            h.checks.invalidate([key])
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
        editable(new, key)
        protect(
            [o for o in new.outs.values() if key in o["node_ids"]], "outbound", "请先从出站移除成员"
        )
        del new.nodes[key]
        await h.rt.apply(new)
        h.checks.invalidate([key])
        h.events.write("instance", f"自建节点 #{key} 已删除", node_id=key)
        return dict(status="success", revision=h.revision)


@router.post("/checks", status_code=202)
async def checks(request: Request, body: Check):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if not h.core["installed"]:
            raise Problem("Provider 不可用，请检查内核和节点", 503, "no_provider")
        ids = body.resolve(h.net)
        if not any(h.rt.valid(k) for k in ids):
            raise Problem("所选节点的 Provider 不可用", 503, "no_provider")
        return task(
            h,
            h.checks.batch,
            len(ids),
            [dict(node_id=k, status="queued") for k in ids],
            kind="checks",
        )


class SubscriptionFields(Model):
    name: str = Field(default=None, pattern=r"\S")
    url: str = ""
    include: str = ""
    exclude: str = ""
    reset_cycle_months: int | None = None

    @field_validator("reset_cycle_months")
    @classmethod
    def valid_cycle(cls, value):
        if value not in (None, 1, 3, 6, 12):
            raise ValueError
        return value


class EditSubscription(SubscriptionFields):
    note: str = Field(default="", max_length=500)


class Subscription(SubscriptionFields):
    name: str = Field(pattern=r"\S")
    url: str


@router.post("/subscriptions", status_code=201)
@router.patch("/subscriptions/{key}")
@router.delete("/subscriptions/{key}")
async def subscription(request: Request, body: dict = {}):
    h = request.app.state.hub
    async with h.lock:
        create = request.method == "POST"
        h.check(request, not create)
        new = deepcopy(h.net)
        if create:
            key = new.next_id(h.db, "subscriptions")
            item = dict.fromkeys(
                (
                    "upload",
                    "download",
                    "total",
                    "expire",
                    "refreshed_at",
                    "synced_at",
                    "sync_error",
                    "refresh_error",
                    "raw",
                    "summary",
                )
            )
            item.update(id=key, environment={}, note="")
            new.subscriptions[key] = item
        else:
            try:
                key = int(request.path_params["key"])
            except ValueError:
                raise Problem("订阅编号无效") from None
            item = require(new.subscriptions, key)
        removed = {}
        if request.method == "DELETE":
            validate(Model, body)
            removed = new.source_nodes(key)
            protect(
                [o for o in new.outs.values() if not removed.keys().isdisjoint(o["node_ids"])],
                "outbound",
                "请先从下列出站移除该订阅的全部成员",
            )
            for nid in removed:
                del new.nodes[nid]
            del new.subscriptions[key]
        else:
            fields = validate(Subscription if create else EditSubscription, body).model_dump(
                exclude_unset=not create
            )
            if not create and not fields.get("url"):
                fields.pop("url", None)
            item.update(fields)
            subscriptions.address(item["url"])
            item["name"] = item["name"].strip()
        changed = await h.rt.apply(new)
        h.checks.invalidate(removed)
        saved = new.subscriptions.get(key)
        h.events.write(
            "subscription", f"订阅 #{key} " + ("已保存" if saved else "已删除"), subscription_id=key
        )
        return dict(
            status="success",
            revision=h.revision,
            id=key,
            changed=changed,
            item=subscription_view(h, saved) if saved else None,
        )


@router.post("/subscriptions/refresh-all", status_code=202)
async def refresh_all(request: Request, body: Model = Model()):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        if any(d["kind"] == "refresh-all" and not job.done() for d, job in h.tasks.values()):
            raise Problem("正在刷新全部订阅", 409, "busy")
        pending = {}
        items = []
        for sid, source in h.net.subscriptions.items():
            if sid in h.fetching:
                items.append(dict(subscription_id=sid, status="skipped", message="订阅正在更新"))
            else:
                pending[sid] = source.copy()
        h.fetching.update(pending)
        return task(
            h,
            lambda data: subscriptions.refresh_all(h, pending, data),
            len(h.net.subscriptions),
            items,
            kind="refresh-all",
        )


@router.post("/subscriptions/{key}/{action}", status_code=202)
async def download_subscription(
    request: Request, key: int, action: Literal["sync", "refresh"], body: Model = Model()
):
    h = request.app.state.hub
    async with h.lock:
        h.check(request, False)
        original = require(h.net.subscriptions, key).copy()
        if key in h.fetching:
            raise Problem("该订阅正在更新", 409, "busy")
        if action == "sync" and not h.core["installed"]:
            raise Problem("同步需先安装 Mihomo", 503, "no_core")
        h.fetching.add(key)
        return task(
            h, lambda data: subscriptions.run(h, key, action == "sync", original, data), 1, []
        )
