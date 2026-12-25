import asyncio
import ssl
from time import monotonic
from typing import Literal

import httpx

from ..logs import now
from ..models import Model, Problem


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

    async def one(self, data, item):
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
                    await inst.request("version")
                except Problem:
                    port = None
            if port is None:
                state, ms, reason = "unknown", None, "Provider 入口或控制接口异常"
            else:
                try:
                    state, ms, reason = await self.request(port, health)
                except TimeoutError:
                    state, ms, reason = "failed", None, "检测超时"
                except (httpx.HTTPError, OSError, ValueError):
                    state, ms, reason = "failed", None, "网络或证书校验失败"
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
                    state=state, time=now(), source="manual", latency_ms=ms, reason=reason
                )
                h.results[key] = result
                item.update(status=state, health=result)
                h.events.write(
                    "health",
                    f"节点 #{key} " + (reason or f"检测成功 {ms} ms"),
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
