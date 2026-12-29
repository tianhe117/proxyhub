import asyncio
import errno
import json
from contextlib import suppress

import httpx

from ..models import Problem
from ..services.auto import align
from . import core
from .mihomo import Gateway, Instance, check_config, gateway, pooled_gateway, provider, reclaim
from .ports import LOOP, Allocator, owned, probe_bind


# Positive IDs are Gateways. Provider self is 0, subscription N is -N.
def provider_key(node):
    return -(node.get("subscription_id") or 0)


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
        self.recovery = set()

    async def open(self):
        await asyncio.to_thread(reclaim, self.root)
        self.http = httpx.AsyncClient(trust_env=False, timeout=1)
        if await asyncio.to_thread(core.recover, self.binary.parent):
            self.h.events.write("core", "检测到中断的替换，已还原内核文件")
        await core.identify(self)
        if self.h.core["installed"]:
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
            if inst.key <= 0:
                await self.isolate(False, {inst.key})
            await self.stop(inst.key)
            self.recovery.add(inst.key)
            self.errors[inst.key] = inst.name + " 意外退出，等待守护恢复"
            self.h.events.write("instance", self.errors[inst.key], True)

    async def monitor(self):
        while True:
            await asyncio.sleep(self.h.config.supervisor.interval)
            async with self.h.lock:
                await self.recover_once()
                await self.observe()

    async def recover_once(self):
        if not self.recovery:
            return
        plans = self.plans(self.h.net)
        for key in sorted(self.recovery):
            self.recovery.discard(key)
            if key not in plans or key in self.live:
                continue
            await self.launch(key, plans[key])
            failed = key not in self.live
            name = f"Gateway #{key}" if key > 0 else f"Provider {-key or 'self'}"
            if failed:
                self.errors[key] = name + " 自动恢复失败，已停止重试 · " + self.errors[key]
            self.h.events.write(
                "instance", self.errors[key] if failed else name + " 自动恢复成功", failed
            )

    async def preflight_all(self, binary):
        # First install may have persisted nodes but no runtime port allocation.
        allocated = []
        try:
            for nid in self.h.net.nodes.keys() - self.mapping.keys():
                self.mapping[nid] = self.ports.take()
                allocated.append(nid)
            for cfg in self.plans(self.h.net, installed=True).values():
                await check_config(self, cfg, binary)
        except BaseException:
            for nid in allocated:
                self.ports.reserved.discard(self.mapping.pop(nid))
            raise

    async def restart(self, data, swap=None):
        if not swap:
            if not self.h.core["installed"]:
                raise Problem("请先安装 Mihomo")
            data["stage"] = "检查"
            await self.preflight_all(self.binary)
        failure = ""
        self.epoch += 1
        data["stage"] = "停止"
        try:
            for key in sorted(self.live, reverse=True):
                await self.stop(key)
            self.recovery.clear()
            self.errors.clear()
            if swap:
                data["stage"] = "替换"
                await swap()
        except (Problem, OSError, TimeoutError, RuntimeError) as exc:
            failure = str(exc) if isinstance(exc, Problem) else data["stage"] + "失败"
            if (self.binary.parent / ".rollback").exists():
                self.h.core.update(installed=False, version=None, previous_version=None)
                self.errors["core"] = "内核文件无法确认，请停止应用并检查恢复记录"
        data["stage"] = "恢复"
        result = await self.service(self.enabled, startup=True)
        result.update(
            core=self.h.core.copy(),
            providers=sum(k <= 0 for k in self.live),
            instances=sorted(self.live),
        )
        if failure:
            result["status"] = "failed"
        result["message"] = " · ".join(
            filter(
                None,
                [
                    failure,
                    "Mihomo " + (self.h.core["version"] or "未安装"),
                    "Provider %d / Gateway %d" % (result["providers"], result["gateways"]),
                    *result["errors"],
                ],
            )
        )
        self.h.events.write(
            "system", "Restart All · " + result["message"], result["status"] != "success"
        )
        return result

    async def observe(self):
        for key, inst in self.live.items():
            try:
                await inst.inspect()
                inst.unknown = False
                if key > 0:
                    align(self.h, inst)
                self.errors.pop(key, None)
            except Problem as exc:
                inst.unknown = True
                self.errors[key] = str(exc)

        if self.mapping:
            unavailable = {
                provider_key(n) for k, n in self.h.net.nodes.items() if not self.valid(k)
            }
            if unavailable:
                await self.isolate(False, unavailable)
            try:
                await self.resume()
            except Problem as exc:
                self.errors["resume"] = str(exc)
            else:
                self.errors.pop("resume", None)

    def plans(self, net, installed=None):
        if installed is None:
            installed = self.h.core["installed"]
        configs = {}
        if net.nodes and installed:
            groups = {}
            for nid, node in net.nodes.items():
                groups.setdefault(provider_key(node), {})[nid] = node
            for key, nodes in groups.items():
                env = net.subscriptions[-key]["environment"] if key else {}
                configs[key] = provider(nodes, self.mapping, env)
        for key, o in net.outs.items():
            inputs = net.bindings(key)
            if self.enabled and inputs and o["type"] == "DIRECT":
                configs[key] = gateway(inputs)
            elif self.enabled and inputs and o["node_ids"] and installed:
                configs[key] = pooled_gateway(
                    inputs, o["node_ids"], o["default_node_id"], self.mapping
                )
        return configs

    def precheck(self, config):
        for li in config["listeners"]:
            host, port = li["listen"], li["port"]
            for proto in ["tcp", "udp"] if li.get("udp") else ["tcp"]:
                if any(i.alive and (host, port, proto) in i.sockets for i in self.live.values()):
                    continue
                try:
                    probe_bind(host, port, proto)
                except OSError as exc:
                    name = li["name"].replace("in", "入站 #").replace("node", "节点 #")
                    endpoint = f"{name} 端口 {port}/{proto.upper()}"
                    if exc.errno == errno.EADDRINUSE:
                        raise Problem(f"{endpoint} 已被占用", 409, "port_conflict") from None
                    if exc.errno in (errno.EACCES, errno.EPERM):
                        hint = (
                            "请改用 1024～9999 的空闲端口" if port < 1024 else "请检查系统端口权限"
                        )
                        raise Problem(
                            f"{endpoint} 监听权限不足，{hint}", 409, "port_permission"
                        ) from None
                    raise Problem(
                        f"{endpoint} 无法监听，请检查系统网络和资源限制", 503, "bind_failed"
                    ) from None

    async def prepare(self, key, config):
        self.precheck(config)
        inst = (Gateway if key > 0 else Instance)(self, key, config)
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
            if inst.key > 0 and inst.pooled:
                target = inst.config["proxy-groups"][0]["default-selected"]
                await self.verify(int(target[1:]))
            await inst.start()
        except BaseException:
            await inst.stop()
            raise
        self.recovery.discard(key)
        self.live[key] = inst
        if key > 0:
            align(self.h, inst)
        watcher = asyncio.create_task(self.watch_exit(inst, inst.proc))
        self.watchers.add(watcher)
        watcher.add_done_callback(self.watchers.discard)
        self.errors.pop(key, None)
        self.h.events.write("instance", inst.name + " 已启动")

    async def stop(self, key):
        self.recovery.discard(key)
        inst = self.live.get(key)
        if inst:
            await inst.stop()
            self.epoch += 1
            del self.live[key]
            self.h.events.write("instance", inst.name + " 已停止")
        self.errors.pop(key, None)

    async def launch(self, key, cfg, prepared=None):
        try:
            await self.start(prepared or await self.prepare(key, cfg))
        except (Problem, OSError, TimeoutError) as exc:
            reason = str(exc) if isinstance(exc, Problem) else "实例启动失败"
            name = f"Gateway #{key}" if key > 0 else f"Provider {-key or 'self'}"
            self.errors[key] = f"{name} {reason}"
            self.h.events.write("instance", self.errors[key], True)

    async def service(self, enabled, startup=False):
        self.enabled = enabled
        self.epoch += 1
        if (enabled or startup) and self.h.core["installed"]:
            for key, cfg in self.plans(self.h.net).items():
                if (key > 0 or startup) and key not in self.live:
                    await self.launch(key, cfg)
        if not enabled:
            self.recovery = {k for k in self.recovery if k <= 0}
            for key in list(self.live):
                if key > 0:
                    await self.stop(key)
            self.errors = {k: v for k, v in self.errors.items() if not isinstance(k, int) or k <= 0}
        self.h.events.write("system", "服务开关已开启" if enabled else "服务已停止")
        return dict(
            status="partial" if self.errors else "success",
            errors=list(self.errors.values()),
            service_enabled=self.enabled,
            gateways=sum(k > 0 for k in self.live),
        )

    async def convert(self, new, key):
        # OUT-05 deliberately commits before restarting. Never roll back the type.
        h = self.h
        cfg = self.plans(new)[key] if key in self.live else None
        prepared = await self.prepare(key, cfg) if cfg else None
        try:
            new.commit(h.db, h.net)
            h.net = new
            h.revision += 1
            if prepared is None:
                return []
            await self.stop(key)
            await self.launch(key, cfg, prepared)
            return [key]
        finally:
            if prepared and self.live.get(key) is not prepared:
                await prepared.stop()

    async def disconnect(self):
        errors = []
        for key, gw in self.live.items():
            if key > 0 and not await gw.clear():
                errors.append(dict(outbound_id=key, message=f"Gateway #{key} 连接清理失败"))
        return dict(
            status="partial" if errors else "success",
            errors=errors,
            gateways=sum(k > 0 for k in self.live),
            service_enabled=self.enabled,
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
        providers = {k for k in changed if k <= 0}
        committing = False
        pending = {}
        previous = changed & self.live.keys()
        try:
            for k in sorted(changed & after.keys()):
                pending[k] = await self.prepare(k, after[k])
            try:
                if providers & self.live.keys():
                    await self.isolate(True, providers)
                for k in sorted(changed, reverse=True):
                    await self.stop(k)
                for k, inst in pending.items():
                    await self.start(inst)
                if providers:
                    await self.resume(providers)
                committing = True
                new.commit(h.db, h.net)
            except Exception as exc:
                if any(self.live[k] is pending.get(k) for k in providers & self.live.keys()):
                    # If control is unavailable during rollback, close affected gateways.
                    try:
                        await self.isolate(True, providers)
                    except Problem:
                        for k, gw in list(self.live.items()):
                            if k > 0 and gw.pooled and self.depends(gw, providers):
                                await self.stop(k)
                                self.errors[k] = gw.name + " 回滚保护性停止"
                                previous.add(k)
                for key, inst in reversed(pending.items()):
                    if self.live.get(key) is inst:
                        await self.stop(key)
                for key in sorted(previous):
                    if key not in self.live:
                        await self.launch(key, before[key])
                if providers:
                    with suppress(Problem):
                        await self.resume(providers)
                failed = [
                    k
                    for k in previous
                    if k not in self.live or getattr(self.live[k], "blocked", None)
                ]
                failed.extend(
                    k
                    for k, inst in self.live.items()
                    if k > 0
                    and inst.blocked
                    and k not in failed
                    and provider_key(h.net.nodes[inst.blocked]) in providers
                )
                reason = str(exc) if isinstance(exc, Problem) else "实例应用或保存失败"
                recovery = f"未恢复实例 {failed}" if failed else "原配置已保留，原运行实例已恢复"
                h.events.write("instance", reason + "，" + recovery, True)
                raise Problem(
                    reason + "，" + recovery,
                    503,
                    "apply_failed",
                    unrecovered=failed,
                    stage="保存" if committing else "应用",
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
            raise Problem("请先安装 Mihomo", 503, "no_core")
        port = self.ports.take()
        try:
            inst = Instance(self, 0, provider({1: node}, {1: port}))
            try:
                await inst.preflight()
            finally:
                await inst.stop()
        finally:
            self.ports.reserved.discard(port)

    def provider_for(self, nid):
        node = self.h.net.nodes.get(nid)
        return self.live.get(provider_key(node)) if node else None

    def valid(self, nid):
        inst = self.provider_for(nid)
        return bool(
            inst
            and inst.alive
            and all((LOOP, self.mapping.get(nid), p) in inst.sockets for p in ("tcp", "udp"))
        )

    async def verify(self, nid):
        inst = self.provider_for(nid)
        if inst:
            inst.sockets = await asyncio.to_thread(owned, inst.proc.pid) if inst.alive else set()
        if not self.valid(nid):
            raise Problem(f"节点 #{nid} 的 Provider 入口不可用", 503, "no_provider")

    def depends(self, inst, sources):
        return any(
            provider_key(self.h.net.nodes[nid]) in sources
            for nid in self.h.net.outs[inst.key]["node_ids"]
        )

    async def block(self, gw, target):
        try:
            if not await gw.select(None):
                raise Problem("阻断时连接清理失败", 503, "block_failed")
        except Problem:
            await self.stop(gw.key)
            self.errors[gw.key] = gw.name + " 无法确认阻断，已停止"
            self.h.events.write("instance", self.errors[gw.key], True)
            return
        gw.blocked = target
        self.epoch += 1
        self.h.events.write("instance", f"{gw.name} 节点 #{target} 入口不可用，已阻断", True)

    async def isolate(self, planned, sources):
        for key, inst in list(self.live.items()):
            if key <= 0 or not inst.pooled or inst.blocked is not None:
                continue
            if not self.depends(inst, sources):
                continue
            try:
                target = await inst.read_pick()
                if target and provider_key(self.h.net.nodes[target]) not in sources:
                    continue
                if not planned and self.valid(target):
                    continue
                if not planned:
                    await self.block(inst, target)
                    continue
                inst.blocked = target
                await inst.select(None, cleanup=False)
            except Problem:
                if planned:
                    raise
                await self.stop(key)
                self.errors[key] = f"Gateway #{key} 无法确认阻断，已停止"
            else:
                self.h.events.write("instance", inst.name + " 临时阻断")
                self.epoch += 1

    async def resume(self, sources=None):
        for key, inst in self.live.items():
            if key > 0 and inst.blocked is not None and self.valid(inst.blocked):
                if (
                    sources is not None
                    and provider_key(self.h.net.nodes[inst.blocked]) not in sources
                ):
                    continue
                await inst.select(inst.blocked, cleanup=False)
                align(self.h, inst)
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
