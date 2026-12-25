import asyncio
from contextlib import suppress

import httpx

from ..models import Problem
from .mihomo import Instance, gateway, reclaim, version
from .ports import ANY, Allocator, available


class Runtime:
    def __init__(self, h):
        self.h = h
        self.root = h.root
        self.binary = self.root / "bin" / "mihomo"
        self.ports = Allocator(h.config.web.port)
        self.live = {}
        self.errors = {}
        self.enabled = True
        self.epoch = 0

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
            await self.service(True)
        elif self.binary.exists():
            self.errors["core"] = "Mihomo 版本或执行权限异常"
        self.guard = asyncio.create_task(self.monitor())

    async def close(self):
        self.guard.cancel()
        with suppress(asyncio.CancelledError):
            await self.guard
        for key in sorted(self.live, reverse=True):
            await self.stop(key)
        await self.http.aclose()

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

    def plans(self, net):
        configs = {}
        for key, o in net.outs.items():
            inputs = net.bindings(key)
            if self.enabled and inputs and o["type"] == "DIRECT":
                configs[key] = gateway(inputs)
        return configs

    def precheck(self, config):
        for li in config["listeners"]:
            port = li["port"]
            if any(i.alive and (ANY, port, "tcp") in i.sockets for i in self.live.values()):
                continue
            if not available(li["listen"], port, li.get("udp", False)):
                proto = "UDP" if available(li["listen"], port, False) else "TCP"
                raise Problem(
                    f"入站 #{li['name'][2:]} 端口 {port}/{proto} 已被占用", 409, "port_conflict"
                )

    async def prepare(self, key, config):
        self.precheck(config)
        inst = Instance(self, key, config)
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
            await inst.start()
        except BaseException:
            await inst.stop()
            raise
        self.live[key] = inst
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

    async def service(self, enabled):
        self.enabled = enabled
        self.epoch += 1
        if enabled and self.h.core["installed"]:
            for key, cfg in self.plans(self.h.net).items():
                if key not in self.live:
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

    async def apply(self, new):
        h = self.h
        before = self.plans(h.net)
        after = self.plans(new)
        changed = (
            {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
            if h.core["installed"]
            else set()
        )
        pending = {}
        previous = changed & self.live.keys()
        try:
            for k in sorted(changed & after.keys()):
                pending[k] = await self.prepare(k, after[k])
            try:
                for k in sorted(changed, reverse=True):
                    await self.stop(k)
                for k, inst in pending.items():
                    await self.start(inst)
                new.commit(h.db, h.net)
            except Exception as exc:
                for key, inst in pending.items():
                    if self.live.get(key) is inst:
                        await self.stop(key)
                for key in sorted(previous):
                    if key not in self.live:
                        await self.launch(key, before[key])
                failed = [k for k in previous if k not in self.live]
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
