import json
import os
import re
import subprocess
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


def generate(snapshot, address, secret):
    proxies = [
        item["params"] | {"name": f"node-{item['id']}"} for item in snapshot["nodes"]
    ]
    groups = []
    for group in snapshot["outbounds"]:
        if not group["inbound_ids"]:
            continue
        if (
            group["kind"] != "manual"
            or group["default_node_id"] not in group["node_ids"]
        ):
            raise Problem("出站配置无效", "invalid_config")
        groups.append(
            {
                "name": f"out-{group['id']}",
                "type": "select",
                "proxies": [f"node-{key}" for key in group["node_ids"]],
                "default-selected": f"node-{group['default_node_id']}",
            }
        )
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
                "PUT" if selection else "GET",
                "http://" + address + path,
                json=selection,
                headers={"Authorization": "Bearer " + secret},
            )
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
