import asyncio
import json
from contextlib import suppress

import httpx

from ..models import Problem
from .mihomo import Gateway, Instance, gateway, manual, provider, reclaim, version
from .ports import LOOP, Allocator, can_bind, owned


class Runtime:
    def __init__(self, h):
        self.h = h
        self.root = h.root
        self.binary = self.root / "bin" / "mihomo"
        self.ports = Allocator(h.config.web.port)
        self.live = {}
        self.mapping = {}
        self.errors = {}
        self.enabled = True
        self.epoch = 0
        self.watchers = set()

    async def open(self):
        await asyncio.to_thread(reclaim, self.root)
        self.http = httpx.AsyncClient(trust_env=False, timeout=1)
        v = await version(self.binary)
        self.h.core.update(
            installed=bool(v),
            version=v,
            previous_version=await version(self.binary.with_name("mihomo.previous")),
        )
        if v:
            for key in self.h.net.nodes:
                self.mapping[key] = self.ports.take()
            await self.service(True, startup=True)
        elif self.binary.exists():
            self.errors["core"] = "Mihomo 版本或执行权限异常"
        self.guard = asyncio.create_task(self.monitor())

    async def close(self):
        self.guard.cancel()
        with suppress(asyncio.CancelledError):
            await self.guard
        async with self.h.lock:
            for key in sorted(self.live, reverse=True):
                await self.stop(key)
        await asyncio.gather(*self.watchers, return_exceptions=True)
        await self.http.aclose()

    async def watch_exit(self, inst, process):
        await process.wait()
        async with self.h.lock:
            if self.live.get(inst.key) is not inst:
                return
            await self.stop(inst.key)
            self.errors[inst.key] = inst.name + " 意外退出"
            self.h.events.write("instance", self.errors[inst.key], True)
            if not inst.key:
                await self.isolate(False)

    async def monitor(self):
        while True:
            await asyncio.sleep(self.h.config.supervisor.interval)
            async with self.h.lock:
                await self.observe()

    async def observe(self):
        for key, inst in self.live.items():
            try:
                await inst.inspect()
                inst.unknown = False
                self.errors.pop(key, None)
            except Problem as exc:
                inst.unknown = True
                self.errors[key] = str(exc)

        if self.mapping:
            if any(not self.valid(k) for k in self.mapping):
                await self.isolate(False)
            try:
                await self.resume()
            except Problem as exc:
                self.errors[0] = str(exc)

    def plans(self, net):
        configs = {}
        if net.nodes and self.h.core["installed"]:
            configs[0] = provider(net.nodes, self.mapping)
        for key, o in net.outs.items():
            inputs = net.bindings(key)
            if self.enabled and inputs and o["type"] == "DIRECT":
                configs[key] = gateway(inputs)
            elif self.enabled and inputs and o["node_ids"] and self.h.core["installed"]:
                configs[key] = manual(inputs, o["node_ids"], o["default_node_id"], self.mapping)
        return configs

    def precheck(self, config):
        for li in config["listeners"]:
            host, port = li["listen"], li["port"]
            for proto in ["tcp", "udp"] if li.get("udp") else ["tcp"]:
                if any(i.alive and (host, port, proto) in i.sockets for i in self.live.values()):
                    continue
                if not can_bind(host, port, proto):
                    name = li["name"].replace("in", "入站 #").replace("node", "节点 #")
                    raise Problem(
                        f"{name} 端口 {port}/{proto.upper()} 已被占用", 409, "port_conflict"
                    )

    async def prepare(self, key, config):
        self.precheck(config)
        inst = (Gateway if key else Instance)(self, key, config)
        try:
            await inst.preflight()
            return inst
        except BaseException:
            await inst.stop()
            raise

    async def start(self, inst):
        key = inst.key
        if key in self.live:
            raise Problem("原实例尚未退出", 409, "busy")
        self.epoch += 1
        try:
            if inst.key and inst.manual:
                target = inst.config["proxy-groups"][0]["default-selected"]
                await self.verify(int(target[1:]))
            await inst.start()
        except BaseException:
            await inst.stop()
            raise
        self.live[key] = inst
        watcher = asyncio.create_task(self.watch_exit(inst, inst.proc))
        self.watchers.add(watcher)
        watcher.add_done_callback(self.watchers.discard)
        self.errors.pop(key, None)
        self.h.events.write("instance", inst.name + " 已启动")

    async def stop(self, key):
        inst = self.live.get(key)
        if inst:
            await inst.stop()
            self.epoch += 1
            del self.live[key]
            self.h.events.write("instance", inst.name + " 已停止")
        self.errors.pop(key, None)

    async def launch(self, key, cfg):
        try:
            await self.start(await self.prepare(key, cfg))
        except (Problem, OSError, TimeoutError) as exc:
            reason = str(exc) if isinstance(exc, Problem) else "实例启动失败"
            self.errors[key] = reason
            self.h.events.write("instance", f"实例 #{key} {reason}", True)

    async def service(self, enabled, startup=False):
        self.enabled = enabled
        self.epoch += 1
        if enabled and self.h.core["installed"]:
            for key, cfg in self.plans(self.h.net).items():
                if (key or startup) and key not in self.live:
                    await self.launch(key, cfg)
        if not enabled:
            for key in list(self.live):
                if key:
                    await self.stop(key)
            self.errors = {k: v for k, v in self.errors.items() if not isinstance(k, int) or not k}
        self.h.events.write("system", "服务开关已开启" if enabled else "服务已停止")
        return dict(
            status="partial" if self.errors else "success",
            errors=list(self.errors.values()),
            service_enabled=self.enabled,
            gateways=sum(bool(k) for k in self.live),
        )

    async def reconcile(self, new):
        h = self.h
        before = self.plans(h.net)
        after = self.plans(new)
        # Pool order and saved default never require a new process.
        for k in before.keys() & after.keys():
            if (
                "proxy-groups" in before[k]
                and before[k]["listeners"] == after[k]["listeners"]
                and before[k]["proxies"] == after[k]["proxies"]
            ):
                after[k] = before[k]
        changed = (
            {
                k
                for k in before.keys() | after.keys()
                if json.dumps(before.get(k), sort_keys=True)
                != json.dumps(after.get(k), sort_keys=True)
            }
            if h.core["installed"]
            else set()
        )
        pending = {}
        previous = changed & self.live.keys()
        try:
            for k in sorted(changed & after.keys()):
                pending[k] = await self.prepare(k, after[k])
            try:
                if 0 in changed and 0 in self.live:
                    await self.isolate(True)
                for k in sorted(changed, reverse=True):
                    await self.stop(k)
                for k, inst in pending.items():
                    await self.start(inst)
                if 0 in changed:
                    await self.resume()
                new.commit(h.db, h.net)
            except Exception as exc:
                if 0 in changed and self.live.get(0) is pending.get(0) and 0 in self.live:
                    # If control is unavailable during rollback, close affected gateways.
                    try:
                        await self.isolate(True)
                    except Problem:
                        for k, gw in list(self.live.items()):
                            if k and gw.manual:
                                await self.stop(k)
                                self.errors[k] = gw.name + " 回滚保护性停止"
                                previous.add(k)
                for key, inst in pending.items():
                    if self.live.get(key) is inst:
                        await self.stop(key)
                for key in sorted(previous):
                    if key not in self.live:
                        await self.launch(key, before[key])
                if 0 in changed:
                    with suppress(Problem):
                        await self.resume()
                failed = [
                    k
                    for k in previous
                    if k not in self.live or getattr(self.live[k], "blocked", None)
                ]
                failed.extend(
                    k for k, inst in self.live.items() if k and inst.blocked and k not in failed
                )
                reason = str(exc) if isinstance(exc, Problem) else "实例应用或保存失败"
                recovery = f"未恢复实例 {failed}" if failed else "原配置已保留，原运行实例已恢复"
                h.events.write("instance", reason + "，" + recovery, True)
                raise Problem(
                    reason + "，" + recovery, 503, "apply_failed", unrecovered=failed
                ) from None
            h.net = new
            h.revision += 1
            return sorted(changed)
        finally:
            for inst in pending.values():
                if inst not in self.live.values():
                    await inst.stop()

    async def validate_node(self, node):
        if not self.h.core["installed"]:
            raise Problem("请先预装 Mihomo 并重启应用", 503, "no_core")
        port = self.ports.take()
        try:
            inst = Instance(self, 0, provider({1: node}, {1: port}))
            try:
                await inst.preflight()
            finally:
                await inst.stop()
        finally:
            self.ports.reserved.discard(port)

    def valid(self, nid):
        inst = self.live.get(0)
        return bool(
            inst
            and inst.alive
            and all((LOOP, self.mapping.get(nid), p) in inst.sockets for p in ("tcp", "udp"))
        )

    async def verify(self, nid):
        inst = self.live.get(0)
        if inst:
            inst.sockets = await asyncio.to_thread(owned, inst.proc.pid) if inst.alive else set()
        if not self.valid(nid):
            raise Problem(f"节点 #{nid} 的 Provider 入口不可用", 503, "no_provider")

    async def isolate(self, planned):
        for key, inst in list(self.live.items()):
            if not key or not inst.manual or inst.blocked is not None:
                continue
            try:
                target = await inst.read_pick()
                if not planned and self.valid(target):
                    continue
                inst.blocked = target
                if not await inst.select(None, cleanup=not planned):
                    raise Problem("阻断时连接清理失败", 503, "block_failed")
            except Problem:
                if planned:
                    raise
                await self.stop(key)
                self.errors[key] = f"Gateway #{key} 无法确认阻断，已停止"
            else:
                self.h.events.write("instance", inst.name + " 临时阻断")
                self.epoch += 1

    async def resume(self):
        for key, inst in self.live.items():
            if key and inst.blocked is not None and self.valid(inst.blocked):
                await inst.select(inst.blocked, cleanup=False)
                inst.blocked = None
                self.h.events.write("instance", inst.name + " 已解除阻断")
                self.epoch += 1

    async def apply(self, new):
        added = new.nodes.keys() - self.mapping.keys()
        removed = self.mapping.keys() - new.nodes.keys()
        allocated = {}
        try:
            if self.h.core["installed"]:
                for key in sorted(added):
                    allocated[key] = self.ports.take()
            self.mapping.update(allocated)
            changed = await self.reconcile(new)
        except BaseException:
            for k, port in allocated.items():
                self.mapping.pop(k, None)
                self.ports.reserved.discard(port)
            raise
        for key in removed:
            self.ports.reserved.discard(self.mapping.pop(key))
        return changed
