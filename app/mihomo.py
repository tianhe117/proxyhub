import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import httpx


class Problem(Exception):
    def __init__(self, message, code="invalid_input", status=422, **details):
        super().__init__(message)
        self.status = status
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
            raise Problem("内核配置检查失败，请检查协议和认证参数", "invalid_config")
        if destination:
            path.replace(destination)


def generate(snapshot, address, secret):
    listeners = []
    for item in snapshot["inbounds"]:
        if not item["bound"]:
            continue
        if item["target"] != {"kind": "direct"}:
            raise Problem("路由目标无效")
        listener = dict(
            name=f"in-{item['id']}",
            type=item["kind"],
            listen=item["listen"],
            port=item["port"],
            proxy="DIRECT",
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
        "proxies": [],
        "proxy-groups": [],
        "rules": ["MATCH,REJECT"],
    }


def control(address, secret, path):
    try:
        with httpx.Client(trust_env=False, timeout=1, follow_redirects=False) as client:
            response = client.get(
                "http://" + address + path,
                headers={"Authorization": "Bearer " + secret},
            )
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError):
        raise Problem("内核控制接口查询异常", "core_unavailable", 503) from None
