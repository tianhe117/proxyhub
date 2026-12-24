import asyncio
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import httpx


class Problem(Exception):
    def __init__(
        self, message, code="invalid_input", status=422, *, log_message=None, **details
    ):
        super().__init__(message)
        self.status = status
        self.log_message = log_message or message
        self.error = dict(message=message, code=code, **details)


def probe(binary):
    try:
        result = subprocess.run(
            [binary, "-v"], check=False, capture_output=True, timeout=4
        )
    except FileNotFoundError:
        return None, "未安装内核"
    except (OSError, subprocess.TimeoutExpired):
        return None, "内核不可执行或检查超时"
    match = re.match(rb"Mihomo Meta (v[\w.-]+) linux amd64\b", result.stdout)
    if result.returncode or not match:
        return None, "无法识别内核版本或平台"
    return match[1].decode(), None


def atomic(path, content):
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def check(root, config, destination=None):
    with TemporaryDirectory(dir=root / "tmp") as tmp:
        path = Path(tmp) / "candidate.yaml"
        # JSON is also YAML. Serialize once so the checked bytes are the launched bytes.
        atomic(path, json.dumps(config, ensure_ascii=False, allow_nan=False).encode())
        try:
            result = subprocess.run(
                [root / "bin/mihomo", "-d", tmp, "-f", path, "-t"],
                timeout=10,
                check=False,
                capture_output=True,
            )
        except subprocess.TimeoutExpired:
            raise Problem("内核配置检查超时", "timeout", 504) from None
        except OSError:
            raise Problem("无法执行内核检查", "core_unavailable", 503) from None
        if result.returncode:
            match = re.search(rb"\bproxy (\d+):", result.stdout + result.stderr)
            problem = Problem(
                "内核配置检查失败，请检查协议和认证参数", "invalid_config"
            )
            if match:
                problem.proxy_index = int(match[1])
            raise problem
        if destination:
            path.replace(destination)


def generate(snapshot, address, secret, health):
    proxies = [
        item["params"] | {"name": f"node-{item['id']}"} for item in snapshot["nodes"]
    ]
    groups = []
    for group in snapshot["outbounds"]:
        if not group["inbound_ids"]:
            continue
        members = group["node_ids"]
        entry = {
            "name": f"out-{group['id']}",
            "proxies": [f"node-{key}" for key in members],
        }
        if group["kind"] == "manual" and group["default_node_id"] in members:
            entry.update(
                {
                    "type": "select",
                    "default-selected": f"node-{group['default_node_id']}",
                }
            )
        elif group["kind"] == "auto" and members:
            entry.update(
                {
                    "type": "fallback",
                    "url": health.url,
                    "interval": health.interval_s,
                    "timeout": health.timeout_s * 1000,
                    "expected-status": health.expected_status,
                    "lazy": not health.check_when_idle,
                }
            )
        else:
            raise Problem("出站配置无效", "invalid_config")
        groups.append(entry)
    listeners = []
    for item in snapshot["inbounds"]:
        if not item["bound"]:
            continue
        target = item["target"]
        if target == {"kind": "direct"}:
            proxy = "DIRECT"
        elif target["kind"] == "outbound" and target.get("id"):
            proxy = f"out-{target['id']}"
        else:
            raise Problem("路由目标无效")
        listener = dict(
            name=f"in-{item['id']}",
            type=item["kind"],
            listen=item["listen"],
            port=item["port"],
            proxy=proxy,
            **item["auth"],
        )
        if item["kind"] in ("mixed", "socks", "shadowsocks"):
            listener["udp"] = True
        listeners.append(listener)
    return {
        "external-controller": address,
        "secret": secret,
        "profile": {"store-selected": False},
        "log-level": "silent",
        "listeners": listeners,
        "proxies": proxies,
        "proxy-groups": groups,
        "rules": ["MATCH,REJECT"],
    }


def control(address, secret, path, selection=None):
    try:
        with httpx.Client(trust_env=False, timeout=1, follow_redirects=False) as client:
            response = client.request(
                "DELETE" if path == "/connections" else "PUT" if selection else "GET",
                "http://" + address + path,
                json=selection,
                headers={"Authorization": "Bearer " + secret},
            )
            if path == "/connections":
                if response.status_code != 204:
                    raise Problem("断开全部连接失败", "upstream_failed", 502)
                return
            if selection:
                if response.status_code == 204:
                    return True
                if 400 <= response.status_code < 500:
                    return False
                raise Problem("切换结果未知")
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError):
        raise Problem("内核控制接口查询异常", "core_unavailable", 503) from None


def current(group, proxy):
    if not isinstance(proxy, dict):
        return None
    return next((n for n in group["node_ids"] if proxy.get("now") == f"node-{n}"), None)


def switch(args, group, node_id):
    path = f"/proxies/out-{group['id']}"
    try:
        success = control(*args, path, {"name": f"node-{node_id}"})
    except Problem:
        try:
            actual = current(group, control(*args, path))
        except Problem:
            actual = None
        if actual is None:
            raise Problem(
                "切换结果未知，请重新查询",
                "core_unavailable",
                503,
                applied=None,
                current_node_id=None,
                persisted=False,
                default_node_id=group["default_node_id"],
            ) from None
        success = actual == node_id
    if not success:
        raise Problem(
            "内核未切换，默认节点保持不变",
            "upstream_failed",
            502,
            applied=False,
            persisted=False,
        )


def health_result(proxy, url):
    record = (proxy.get("extra") or {}).get(url) or {}
    history = record.get("history")
    alive = record.get("alive")
    if not isinstance(history, list) or not history or type(alive) is not bool:
        return {}
    latest = history[-1]
    if not isinstance(latest, dict):
        return {}
    try:
        checked = int(datetime.fromisoformat(latest["time"]).timestamp())
    except (ValueError, KeyError, TypeError, OverflowError):
        return {}
    return {
        "health": "available" if alive else "unavailable",
        "checked_at": checked,
        "delay_ms": latest.get("delay") or None,
        "error": None if alive else "检测失败或状态码不符",
    }


async def detect(address, secret, ids, health):
    limit = asyncio.Semaphore(8)
    params = {
        "url": health.url,
        "expected": health.expected_status,
        "timeout": health.timeout_s * 1000,
    }

    async def one(key):
        path = f"/proxies/node-{key}"
        result = {
            "node_id": key,
            "health": "unknown",
            "delay_ms": None,
            "checked_at": None,
            "error": "控制接口查询异常",
        }
        async with limit:
            try:
                response = await client.get(path + "/delay", params=params)
                if response.status_code not in (200, 503, 504):
                    return result
                proxy = await client.get(path)
                proxy.raise_for_status()
                reading = health_result(proxy.json(), health.url)
                if not reading:
                    return result
                result.update(reading)
                if response.status_code == 504:
                    result["error"] = "检测超时"
                elif response.status_code == 503:
                    result["error"] = "检测失败"
                elif reading["health"] == "unavailable":
                    result["error"] = "状态码不符"
            except (httpx.HTTPError, ValueError, AttributeError, TypeError):
                pass
        return result

    async with httpx.AsyncClient(
        base_url="http://" + address,
        trust_env=False,
        timeout=health.timeout_s + 2,
        headers={"Authorization": "Bearer " + secret},
    ) as client:
        items = await asyncio.gather(*(one(key) for key in ids))
    if all(i["health"] == "unknown" for i in items):
        raise Problem("内核控制接口查询异常", "core_unavailable", 503)
    return items
