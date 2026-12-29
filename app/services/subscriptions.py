import asyncio
import json
import re
import sqlite3
import ssl
from copy import deepcopy
from datetime import UTC, datetime

import httpx
import yaml

from ..config import UniqueLoader
from ..logs import now
from ..models import Health, Problem
from ..runtime.mihomo import InvalidProxy, preflight
from ..runtime.resolver import environment
from . import nodes
from .views import ref

MAX_BYTES = 16 * 1024 * 1024


def address(url):
    try:
        Health.valid_url(url)
        parsed = httpx.URL(url)
        if not parsed.host or parsed.scheme != "https" or parsed.userinfo or parsed.fragment:
            raise ValueError
        return parsed
    except (ValueError, UnicodeError, httpx.InvalidURL):
        raise Problem("请输入有效的 HTTPS 地址，不支持凭据或片段", field="url") from None


def metadata(value):
    fields = dict.fromkeys(("upload", "download", "total", "expire"))
    for part in value.split(";"):
        name, _, val = part.strip().partition("=")
        name, val = name.strip().lower(), val.strip()
        if name not in fields or not re.fullmatch(r"[0-9]{1,19}", val):
            continue
        number = int(val)
        if name == "expire":
            if 0 < number < 253402300800:
                fields[name] = datetime.fromtimestamp(number, UTC).isoformat()
        elif number < 2**63:
            fields[name] = number
    return fields


async def fetch(url, sync, version):
    # Direct transport avoids environment proxies, automatic redirects and
    # the HTTP client info log (which includes the entire request URL).
    target = address(url)
    try:
        async with (
            asyncio.timeout(45),
            httpx.AsyncHTTPTransport(
                verify=ssl.create_default_context(), trust_env=False
            ) as transport,
        ):
            for _ in range(6):
                request = httpx.Request(
                    "GET",
                    target,
                    headers={"User-Agent": "mihomo/" + (version or "v1.19.36").lstrip("v")},
                )
                response = await transport.handle_async_request(request)
                try:
                    if response.has_redirect_location:
                        target = address(str(target.join(response.headers["location"])))
                        continue
                    if not response.is_success:
                        raise Problem(f"订阅服务返回 HTTP {response.status_code}")
                    if sync and (
                        response.status_code == 206 or "content-range" in response.headers
                    ):
                        raise Problem("订阅服务仅返回部分内容，已拒绝同步")
                    info = metadata(response.headers.get("subscription-userinfo", ""))
                    if not sync:
                        return info, None
                    body = bytearray()
                    async for part in response.aiter_bytes():
                        body.extend(part)
                        if len(body) > MAX_BYTES:
                            raise Problem("订阅原文超过 16 MiB")
                    return info, body.decode("utf-8")
                finally:
                    await response.aclose()
            raise Problem("HTTPS 重定向次数过多")
    except TimeoutError:
        raise Problem("订阅请求超时") from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
        if isinstance(exc, UnicodeDecodeError):
            raise Problem("订阅不是有效 UTF-8") from None
        raise Problem("HTTPS 请求失败，请检查网络、证书和主机名") from None


def keywords(text):
    return [s.strip().casefold() for s in re.split("[,\n]", text) if s.strip()]


class SubscriptionLoader(UniqueLoader):
    """Count the expanded YAML tree before constructing mappings or merges."""

    def get_single_data(self):
        root = self.get_single_node()
        remaining = MAX_BYTES * 2

        def visit(node):
            nonlocal remaining
            remaining -= 8
            if remaining < 0:
                raise ValueError
            if isinstance(node, yaml.ScalarNode):
                remaining -= len(node.value)
            elif isinstance(node, yaml.SequenceNode):
                for item in node.value:
                    visit(item)
            else:
                for key, value in node.value:
                    visit(key)
                    visit(value)

        if root:
            visit(root)
            return self.construct_document(root)


def parse(raw, sub):
    try:
        doc = yaml.load(raw, Loader=SubscriptionLoader)
        json.dumps(doc, allow_nan=False, ensure_ascii=False).encode()
    except (ValueError, TypeError, yaml.YAMLError, RecursionError, OverflowError):
        raise Problem("请检查单文档 YAML、重复键、别名和参数类型") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("proxies"), list):
        raise Problem("订阅顶层须包含 proxies 列表")
    seen = set()
    keep, drop = keywords(sub["include"]), keywords(sub["exclude"])
    candidates = []
    for position, obj in enumerate(doc["proxies"], 1):
        name = obj.get("name") if isinstance(obj, dict) else None
        if isinstance(name, str):
            if name in seen:
                raise Problem(f"第 {position} 项与前面的节点原名重复")
            seen.add(name)
            folded = name.casefold()
            if (keep and not any(x in folded for x in keep)) or any(x in folded for x in drop):
                continue
        candidates.append((position, obj))
    return environment(doc), candidates


async def validate(rt, env, candidates):
    skipped = []
    items = []
    for position, obj in candidates:
        try:
            item = nodes.validate(obj)
        except Problem as exc:
            name = obj.get("name") if isinstance(obj, dict) else None
            if not isinstance(name, str) or "://" in name:
                name = None
            skipped.append(dict(position=position, name=name, reason=str(exc)))
        else:
            items.append((position, item))
    while items:
        try:
            await preflight(rt, env, items)
        except InvalidProxy as exc:
            if exc.index >= len(items):
                raise Problem("内核错误位置无法确认") from None
            item = items[exc.index]
            try:
                await preflight(rt, env, [item])
            except InvalidProxy as single:
                if single.index == 0:
                    items.pop(exc.index)
                    skipped.append(dict(position=item[0], name=item[1]["name"], reason=str(single)))
                    continue
            raise Problem("节点单独复核结果不一致") from None
        else:
            return [node for _, node in items], sorted(skipped, key=lambda s: s["position"])
    raise Problem("过滤或校验后没有有效节点")


def different(a, b):
    # bool, int and float are distinct in the persisted protocol parameters.
    return json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True)


def merge(h, new, sid, env, items, skipped):
    old = h.net.source_nodes(sid)
    by_name = {n["name"]: k for k, n in old.items()}
    updated = set()
    candidate = new.next_id(h.db, "nodes")
    added = 0
    for node in items:
        key = by_name.pop(node["name"], None)
        if key is None:
            key = candidate
            candidate += 1
            added += 1
        elif different(old[key]["params"], node["params"]):
            updated.add(key)
        new.nodes[key] = dict(node, id=key, subscription_id=sid)
    removed = set(by_name.values())
    for key in removed:
        del new.nodes[key]
    env_changed = different(h.net.subscriptions[sid]["environment"], env)
    invalid = removed | updated
    if env_changed:
        invalid.update(old)
    affected = []
    empty = []
    if added or invalid:
        for o in new.outs.values():
            pool = o["node_ids"]
            if old.keys().isdisjoint(pool):
                continue
            if removed.intersection(pool):
                pool = [key for key in pool if key not in removed]
                o["node_ids"] = pool
                if o["default_node_id"] not in pool:
                    o["default_node_id"] = pool[0] if pool else None
                if not pool:
                    empty.append(o["id"])
            affected.append(ref(o))
    summary = dict(added=added, updated=len(updated), removed=len(removed), skipped=len(skipped))
    new.subscriptions[sid].update(environment=env, summary=json.dumps(summary))
    return invalid, dict(
        **summary, skipped_items=skipped, affected=affected, empty_outbound_ids=empty
    )


async def refresh_all(h, pending, data):
    items = data["items"]
    skipped = len(items)
    data.update(stage="刷新", completed=skipped)
    queue = iter(pending.items())

    async def worker():
        for sid, original in queue:
            if h.net.subscriptions.get(sid) != original:
                h.fetching.discard(sid)
                result = dict(status="failed", message="订阅已变化，请刷新后重试")
            else:
                # Each source has its own stage. The parent tracks batch progress.
                result = await run(h, sid, False, original, {})
            item = dict(subscription_id=sid, status=result["status"])
            if "message" in result:
                item["message"] = result["message"]
            items.append(item)
            data["completed"] = len(items)

    try:
        async with asyncio.TaskGroup() as group:
            for _ in range(min(3, len(pending))):
                group.create_task(worker())
    finally:
        # Only release unstarted reservations. Finished sources may be busy again.
        for sid, _ in queue:
            h.fetching.discard(sid)

    failed = sum(item["status"] == "failed" for item in items)
    succeeded = len(items) - failed - skipped
    status = (
        "success" if not (failed or skipped) else "failed" if failed == len(items) else "partial"
    )
    return dict(
        status=status,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        message=f"刷新完成，成功 {succeeded} 个，失败 {failed} 个，跳过 {skipped} 个",
    )


async def run(h, sid, sync, original, data):
    op = "同步" if sync else "刷新"
    prefix = f"订阅 #{sid} {op}"
    stage = "下载" if sync else "刷新"
    try:
        data["stage"] = stage
        info, raw = await fetch(original["url"], sync, h.core["version"])
        if sync:
            data["stage"] = stage = "解析"
            env, candidates = await asyncio.to_thread(parse, raw, original)
        async with h.lock:
            if sync:
                data["stage"] = stage = "校验"
                items, skipped = await validate(h.rt, env, candidates)
            data["stage"] = stage = "复核"
            if h.net.subscriptions.get(sid) != original:
                raise Problem("订阅已变化，请刷新后重试", 409, "stale_revision")
            new = deepcopy(h.net)
            sub = new.subscriptions[sid]
            sub.update(**info, refreshed_at=now(), refresh_error=None)
            result = {}
            invalid = set()
            if sync:
                sub.update(raw=raw, synced_at=sub["refreshed_at"], sync_error=None)
                invalid, result = merge(h, new, sid, env, items, skipped)
            data["stage"] = stage = "应用" if sync else "保存"
            changed = await h.rt.apply(new)
            h.checks.invalidate(invalid)
            message = prefix + "成功"
            if sync:
                message += "，新增 {added}，修改 {updated}，删除 {removed}，跳过 {skipped}".format(
                    **result
                )
            h.events.write(
                "subscription",
                message,
                subscription_id=sid,
                outbound_ids=[o["id"] for o in result.get("affected", [])],
            )
            return dict(
                status="success",
                revision=h.revision,
                changed=changed,
                refreshed_at=sub["refreshed_at"],
                synced_at=sub["synced_at"],
                **info,
                **result,
            )
    except Exception as exc:
        problem = exc if isinstance(exc, Problem) else Problem("操作失败，请检查内核和存储")
        stage = problem.body.get("stage", stage)
        message = f"{stage}失败，{problem}"
        async with h.lock:
            if h.net.subscriptions.get(sid) == original:
                field = "sync_error" if sync else "refresh_error"
                try:
                    with h.db:
                        h.db.execute(
                            f"UPDATE subscriptions SET {field}=? WHERE id=?", (message, sid)
                        )
                except sqlite3.Error:
                    message += "，错误状态仅在本次运行保留"
                h.net.subscriptions[sid][field] = message
                h.revision += 1
            h.events.write("subscription", prefix + "，" + message, True, subscription_id=sid)
        return dict(problem.body, stage=stage, preserved=True, message=message)
    finally:
        h.fetching.discard(sid)
