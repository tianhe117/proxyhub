import asyncio
import json
import logging
import re
import ssl
import time

import httpx

from . import mihomo, nodes
from .mihomo import Problem
from .storage import Model, Username

# httpx logs full request URLs at INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)
LIMIT = 10 * 1024 * 1024


class Subscription(Model):
    name: Username
    url: str | None = None
    include_terms: str = ""
    exclude_terms: str = ""


def https(url):
    try:
        parsed = httpx.URL(url)
        if (
            parsed.scheme == "https"
            and parsed.host
            and not parsed.userinfo
            and not re.search(r"\s", url)
        ):
            return url
    except (httpx.InvalidURL, ValueError):
        pass
    raise Problem("请填写有效的 HTTPS 订阅地址")


def get(db, key):
    row = db.execute(
        "SELECT name,url,include_terms,exclude_terms FROM subscription WHERE id=?",
        (key,),
    ).fetchone()
    if not row:
        raise Problem("订阅不存在", "not_found", 404)
    return Subscription(
        name=row[0], url=row[1], include_terms=row[2], exclude_terms=row[3]
    )


def save(db, body, key):
    if key is not None and "url" not in body.model_fields_set:
        body.url = get(db, key).url
    if not body.url:
        raise Problem("请填写 HTTPS 订阅地址")
    values = (body.name, https(body.url), body.include_terms, body.exclude_terms)
    if key is None:
        return db.execute(
            "INSERT INTO subscription(name,url,include_terms,exclude_terms) VALUES(?,?,?,?)",
            values,
        ).lastrowid
    if not db.execute(
        "UPDATE subscription SET name=?,url=?,include_terms=?,exclude_terms=? WHERE id=?",
        (*values, key),
    ).rowcount:
        raise Problem("订阅不存在", "not_found", 404)
    return key


def usage(header):
    fields = {}
    for part in header.split(";"):
        key, _, value = part.partition("=")
        value = value.strip()
        if re.fullmatch("[0-9]{1,19}", value) and int(value) < 2**63:
            fields[key.strip().lower()] = int(value)
    return (
        fields.get("upload"),
        fields.get("download"),
        fields.get("total"),
        fields.get("expire") or None,
    )


async def download(url, version, refresh=False):
    headers = {"User-Agent": "mihomo/" + (version or "v1.19.35").removeprefix("v")}
    try:
        async with (
            asyncio.timeout(30),
            httpx.AsyncClient(
                verify=ssl.create_default_context(),
                trust_env=False,
                timeout=30,
                headers=headers,
            ) as client,
        ):
            for _ in range(4):
                async with client.stream("GET", https(url)) as response:
                    if response.next_request:
                        url = str(response.next_request.url)
                        continue
                    response.raise_for_status()
                    if refresh:
                        return usage(response.headers.get("subscription-userinfo", ""))
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > LIMIT:
                            raise Problem("订阅解压后超过 10 MiB")
                        data.extend(chunk)
                    return data.decode("utf-8-sig")
        raise Problem("订阅重定向超过 3 次", "upstream_failed", 502)
    except UnicodeError:
        raise Problem("订阅不是有效 UTF-8") from None
    except (TimeoutError, httpx.TimeoutException):
        raise Problem("订阅请求超时", "timeout", 504) from None
    except httpx.HTTPStatusError as exc:
        raise Problem(
            f"订阅请求失败，HTTP {exc.response.status_code}", "upstream_failed", 502
        ) from None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        raise Problem(
            "订阅下载失败，请检查网络、地址和证书", "upstream_failed", 502
        ) from None


def terms(text):
    return [v.strip().casefold() for v in re.split("[,\n]", text) if v.strip()]


def candidates(root, source, text):
    doc = nodes.load_yaml(text)
    if not isinstance(doc, dict) or not isinstance(doc.get("proxies"), list):
        raise Problem("订阅需要顶层 proxies 列表")
    include, exclude = terms(source.include_terms), terms(source.exclude_terms)
    names = set()
    batch = []
    skipped = []
    filtered = set()
    for position, node in enumerate(doc["proxies"], 1):
        name = node.get("name") if isinstance(node, dict) else None
        if not isinstance(name, str) or not name.strip():
            skipped.append(
                {"position": position, "name": None, "reason": "名称缺失或非字符串"}
            )
            continue
        if name in names:
            raise Problem(f"订阅内存在重名节点（第 {position} 项）")
        names.add(name)
        folded = name.casefold()
        if (include and not any(v in folded for v in include)) or any(
            v in folded for v in exclude
        ):
            filtered.add(name)
            continue
        try:
            nodes.validate(node)
        except Problem as exc:
            skipped.append({"position": position, "name": name, "reason": str(exc)})
        else:
            batch.append((position, node))

    def failure(items):
        try:
            mihomo.check(
                root,
                {
                    "proxies": [
                        n | {"name": f"node-{i}"} for i, (_, n) in enumerate(items)
                    ],
                    "rules": ["MATCH,REJECT"],
                },
            )
        except Problem as exc:
            if exc.error["code"] != "invalid_config":
                raise
            return exc

    def locate(items, error):
        index = getattr(error, "proxy_index", None)
        if len(items) == 1:
            if index == 0:
                return items[0]
        elif index is not None and index < len(items):
            one = items[index : index + 1]
            if problem := failure(one):
                return locate(one, problem)
        else:
            half = len(items) // 2
            for part in (items[:half], items[half:]):
                if problem := failure(part):
                    return locate(part, problem)
        raise Problem("内核校验失败且无法定位无效节点，已中止同步", "invalid_config")

    while batch:
        error = failure(batch)
        if not error:
            return batch, filtered, sorted(skipped, key=lambda item: item["position"])
        position, node = locate(batch, error)
        batch.remove((position, node))
        skipped.append(
            {
                "position": position,
                "name": node["name"],
                "reason": "内核不支持该协议或参数无效",
            }
        )
    raise Problem("过滤和校验后没有合法节点，原数据已保留", skipped=skipped)


def paths(old, new, prefix=""):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            field = key if re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key) else "[自定义字段]"
            path = prefix + "." + field if prefix else field
            if key not in old or key not in new:
                yield path
            else:
                yield from paths(old[key], new[key], path)
    elif json.dumps(old, sort_keys=True) != json.dumps(new, sort_keys=True):
        yield prefix


def diff(db, key, checked):
    batch, filtered, skipped = checked
    old = {
        name: (i, json.loads(params))
        for i, name, params in db.execute(
            "SELECT id,name,params_json FROM node WHERE subscription_id=? ORDER BY id",
            (key,),
        )
    }
    added, changed, removed, writes = [], [], [], []
    for _, node in batch:
        params = node.copy()
        name = params.pop("name")
        i, before = old.pop(name, (None, {}))
        if i is None:
            added.append({"name": name})
        elif fields := list(paths(before, params)):
            changed.append({"id": i, "name": name, "fields": fields})
        else:
            continue
        writes.append((i, name, json.dumps(params)))
    invalid = {s["name"] for s in skipped}
    for name, (i, _) in old.items():
        reason = (
            "被过滤"
            if name in filtered
            else "校验跳过"
            if name in invalid
            else "来源已移除"
        )
        removed.append({"id": i, "name": name, "reason": reason})
    return {
        "added": added,
        "changed": changed,
        "removed": removed,
        "skipped": skipped,
    }, writes


def commit(db, key, writes):
    for i, name, params in writes:
        if i is None:
            db.execute(
                "INSERT INTO node(subscription_id,name,params_json) VALUES(?,?,?)",
                (key, name, params),
            )
        else:
            db.execute(
                "UPDATE node SET params_json=? WHERE id=? AND subscription_id=?",
                (params, i, key),
            )
    db.execute(
        "UPDATE subscription SET synced_at=? WHERE id=?", (int(time.time()), key)
    )
