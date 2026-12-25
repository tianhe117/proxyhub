import asyncio
import ssl
from time import monotonic, monotonic_ns
from typing import Literal

import httpx

from ..logs import now
from ..models import Model, Problem
from ..runtime.control import provider_key
from . import auto


class Check(Model):
    scope: Literal["all", "source", "nodes", "outbound"]
    node_ids: list[int] | None = None
    source_id: Literal["self"] | int | None = None
    outbound_id: int | None = None

    def resolve(self, net):
        fields = {
            "source": {"source_id"},
            "all": set(),
            "nodes": {"node_ids"},
            "outbound": {"outbound_id"},
        }
        if self.model_fields_set != {"scope"} | fields[self.scope]:
            raise Problem("请指定正确的检测范围")
        ids = list(net.nodes)
        if self.scope == "nodes":
            ids = list(dict.fromkeys(self.node_ids or []))
        elif self.scope == "outbound":
            if self.outbound_id not in net.outs:
                raise Problem("出站不存在", 404, "not_found")
            ids = net.outs[self.outbound_id]["node_ids"]
        elif self.scope == "source":
            if self.source_id != "self" and self.source_id not in net.subscriptions:
                raise Problem("来源不存在")
            ids = list(net.source_nodes(None if self.source_id == "self" else self.source_id))
        if not ids or not set(ids) <= net.nodes.keys():
            raise Problem("节点为空或不存在")
        return ids


class Checks:
    def __init__(self, h):
        self.h = h
        self.version = 0
        self.running = 0
        self.limit = asyncio.Condition()
        self.context = ssl.create_default_context()

        self.completed = {}
        self.schedule = {}
        self.pending = {}
        self.stopping = asyncio.Event()

    def invalidate(self, keys):
        keys = set(keys)
        for key in keys:
            self.h.results.pop(key, None)
            self.completed.pop(key, None)
        reset = []
        for k, gw in self.h.rt.live.items():
            if k > 0 and gw.counter and gw.counter.node in keys:
                gw.counter = auto.Counter(gw.counter.node, None)
                reset.append(k)
        return reset

    def due(self, at):
        h = self.h
        current = {gw.current for k, gw in h.rt.live.items() if k > 0 and gw.alive}
        grouped = {nid for o in h.net.outs.values() for nid in o["node_ids"]}
        due = []
        for key in self.schedule.keys() - h.net.nodes.keys():
            del self.schedule[key]
        for key in h.net.nodes:
            tier = "current" if key in current else "standby" if key in grouped else "ungrouped"
            interval = getattr(h.health, tier + "_interval")
            previous, seconds, deadline = self.schedule.get(key, (None, None, None))
            if (tier, interval) != (previous, seconds):
                deadline = at + interval
            elif at >= deadline:
                if key not in self.pending:
                    due.append(key)
                deadline += ((at - deadline) // interval + 1) * interval
            self.schedule[key] = (tier, interval, deadline)
        return due

    async def scheduled(self, key):
        try:
            await self.one({"completed": 0}, {"node_id": key}, "scheduled")
        except Exception:
            self.h.events.write("health", f"节点 #{key} 定时检测异常", True)
        finally:
            self.pending.pop(key, None)

    async def run(self):
        decision = monotonic() + auto.INTERVAL
        while not self.stopping.is_set():
            try:
                async with self.h.lock:
                    at = monotonic()
                    if at >= decision:
                        decision += ((at - decision) // auto.INTERVAL + 1) * auto.INTERVAL
                        await auto.round_once(self.h)
                    for key in self.due(monotonic()):
                        self.pending[key] = asyncio.create_task(self.scheduled(key))
            except Exception:
                self.h.events.write("health", "调度异常，下轮重试", True)
            try:
                await asyncio.wait_for(
                    self.stopping.wait(), max(0.01, min(0.25, decision - monotonic()))
                )
            except TimeoutError:
                pass

    async def close(self):
        self.stopping.set()
        await self.worker
        jobs = list(self.pending.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    async def request(self, port, health):
        start = monotonic()
        async with asyncio.timeout(health.timeout):
            async with httpx.AsyncClient(
                proxy=f"socks5://127.0.0.1:{port}",
                trust_env=False,
                verify=self.context,
                follow_redirects=False,
                timeout=None,
            ) as client:
                async with client.stream("GET", health.url) as response:
                    if response.status_code != health.expected_status:
                        return (
                            "failed",
                            None,
                            f"状态码 {response.status_code}，期望 {health.expected_status}",
                        )
                    return "success", round(1000 * (monotonic() - start)), None

    async def one(self, data, item, source="manual"):
        h = self.h
        key = item["node_id"]
        async with self.limit:
            await self.limit.wait_for(lambda: self.running < h.health.max_concurrency)
            self.running += 1
        try:
            item["status"] = "running"
            async with h.lock:
                inst = h.rt.provider_for(key)
                version = self.version
                health = h.health
                port = h.rt.mapping.get(key)
                try:
                    await h.rt.verify(key)
                except Problem:
                    port = None
                    if key in h.net.nodes:
                        await h.rt.isolate(False, {provider_key(h.net.nodes[key])})
            if port is not None:
                try:
                    await inst.request("version")
                    if (
                        inst is not h.rt.provider_for(key)
                        or not inst.alive
                        or version != self.version
                    ):
                        port = None
                except Problem:
                    port = None
            if port is None:
                state, ms, reason = "unknown", None, "Provider 入口或控制接口异常"
            else:
                try:
                    state, ms, reason = await self.request(port, health)
                except TimeoutError:
                    state, ms, reason = "failed", None, "检测超时"
                except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
                    state, ms, reason = "failed", None, "网络或证书校验失败"
            stamp, finished = monotonic_ns(), now()
            async with h.lock:
                if (
                    key not in h.net.nodes
                    or version != self.version
                    or inst is not h.rt.provider_for(key)
                ):
                    item.update(status="unknown", message="检测依据已变更")
                    return
                if not h.rt.valid(key):
                    state, ms, reason = "unknown", None, "Provider 入口不可用"
                result = dict(
                    state=state, time=finished, source=source, latency_ms=ms, reason=reason
                )
                if stamp > self.completed.get(key, -1):
                    self.completed[key] = stamp
                    h.results[key] = result
                item.update(status=state, health=result)
                h.events.write(
                    "health",
                    ("定时" if source == "scheduled" else "人工")
                    + f"节点 #{key} "
                    + (reason or f"检测成功 {ms} ms"),
                    state != "success",
                    node_id=key,
                    source_id=h.net.nodes[key].get("subscription_id") or "self",
                )
        finally:
            data["completed"] += 1
            async with self.limit:
                self.running -= 1
                self.limit.notify_all()

    async def batch(self, data):
        await asyncio.gather(*(self.one(data, item) for item in data["items"]))
        bad = [i for i in data["items"] if i["status"] != "success"]
        return dict(status="partial" if bad else "success", errors=bad, total=data["total"])
