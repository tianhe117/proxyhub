import asyncio
import json
import os
import re
import secrets
import signal
import tempfile
import time
from contextlib import suppress
from pathlib import Path

import httpx
import yaml

from ..models import Problem
from .ports import ANY, LOOP, hold_listeners, owned


def listener(i):
    proto = i["protocol"]
    options = i["options"]
    item = dict(
        name=f"in{i['id']}",
        type="socks" if proto == "socks5" else proto,
        listen=ANY,
        port=i["port"],
    )
    if proto == "vmess":
        item["users"] = [dict(username="user", uuid=options["uuid"], alterId=options["alter_id"])]
        if options["network"] == "ws":
            item["ws-path"] = options["ws_path"]
    elif proto == "shadowsocks":
        item.update(options)
    else:
        item["users"] = (
            [dict(username=options["username"], password=options["password"])]
            if "username" in options
            else []
        )
        if "udp" in options:
            item["udp"] = options["udp"]
    return item


def gateway(inputs):
    return {"listeners": [dict(listener(i), proxy="DIRECT") for i in inputs]}


def identity(pid):
    path = Path("/proc") / str(pid)
    stat = (path / "stat").read_text().rsplit(")", 1)[1].split()
    return [pid, stat[19], str((path / "exe").readlink()), str((path / "cwd").readlink())]


def reclaim(root):
    runtime = root / "runtime"
    binary = root / "bin" / "mihomo"
    owners = {}
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            item = identity(int(path.name))
        except OSError:
            continue
        work = Path(item[3])
        if (
            work.is_relative_to(runtime)
            and Path(item[2].removesuffix(" (deleted)")).name == "mihomo"
        ):
            if work in owners:
                raise RuntimeError("检测到重复的残留内核，请检查运行目录")
            owners[work] = item
    for folder, item in owners.items():
        marker = folder / "process.json"
        if not marker.exists() or json.loads(marker.read_text()) != item or item[2] != str(binary):
            raise RuntimeError("无法核实残留内核归属，请检查运行目录")
    for folder, item in sorted(owners.items()):
        pid = item[0]
        with suppress(ProcessLookupError, FileNotFoundError):
            if identity(pid) == item:
                os.kill(pid, signal.SIGTERM)
                for _ in range(60):
                    time.sleep(0.05)
                    if identity(pid) != item:
                        break
                else:
                    raise RuntimeError("残留内核尚未退出")
    for marker in runtime.glob("*/*/process.json"):
        marker.unlink()
    for path in runtime.glob("*/*/config.yaml"):
        path.unlink()


class InvalidProxy(Problem):
    def __init__(self, index):
        super().__init__("Mihomo 节点协议或参数无效", 422, "invalid_config")
        self.index = index


async def command(binary, *args):
    try:
        p = await asyncio.create_subprocess_exec(
            binary, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
    except OSError:
        raise Problem("无法执行 Mihomo，请检查文件和权限", 503, "no_core") from None
    try:
        output, _ = await asyncio.wait_for(p.communicate(), 8)
    except asyncio.TimeoutError:
        raise Problem("内核检查超时", 503, "timeout") from None
    finally:
        if p.returncode is None:
            p.kill()
            await p.wait()
    if p.returncode:
        match = re.search(rb'level=error msg="proxy (\d+):', output)
        if match:
            raise InvalidProxy(int(match[1]))
        raise Problem("Mihomo 配置校验失败，请核对协议及参数", 422, "invalid_config")
    return output


async def version(binary):
    if binary.is_file():
        try:
            output = await command(binary, "-v")
            match = re.search(rb"Mihomo (?:Meta )?(v[0-9][\w.+-]*) linux amd64", output)
            if match:
                return match[1].decode()
        except Problem:
            pass
    return None


def write_config(folder, config):
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / "config.yaml"
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as tmp:
        try:
            yaml.safe_dump(config, tmp, sort_keys=False, allow_unicode=True)
            tmp.flush()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return ["-d", str(folder), "-f", str(path)]


async def check_config(rt, config, binary=None):
    with tempfile.TemporaryDirectory(dir=rt.root / "runtime") as tmp:
        args = await asyncio.to_thread(write_config, Path(tmp), config)
        await command(binary or rt.binary, "-t", *args)


async def preflight(rt, env, items):
    proxies = [{**node["params"], "name": f"n{i}"} for i, (_, node) in enumerate(items)]
    await check_config(rt, dict(env, proxies=proxies))


class Instance:
    def __init__(self, runtime, key, config):
        self.rt = runtime
        self.key = key
        source = str(-key) if key else "self"
        self.name = f"Gateway #{key}" if key > 0 else "Provider " + source
        self.folder = (
            runtime.root
            / "runtime"
            / ("gateways/" + str(key) if key > 0 else "providers/" + source)
        )
        self.port = runtime.ports.take()
        self.secret = secrets.token_urlsafe(32)
        self.config = {
            "allow-lan": False,
            "log-level": "silent",
            "rules": ["MATCH,REJECT"],
            "profile": {"store-selected": False},
            "external-controller": f"{LOOP}:{self.port}",
            "secret": self.secret,
            **config,
        }
        self.expected = {(LOOP, self.port, "tcp"): "控制接口"}
        for li in config["listeners"]:
            for proto in ["tcp", "udp"] if li.get("udp") else ["tcp"]:
                self.expected[li["listen"], li["port"], proto] = li["name"]
        self.proc = None
        self.held = []
        self.sockets = set()
        self.current = None
        self.unknown = False

    @property
    def alive(self):
        return self.proc is not None and self.proc.returncode is None

    async def preflight(self):
        await check_config(self.rt, self.config)

    async def request(self, path, method="GET", **kwargs):
        try:
            resp = await self.rt.http.request(
                method,
                f"http://{LOOP}:{self.port}/{path}",
                headers={"Authorization": "Bearer " + self.secret},
                **kwargs,
            )
            resp.raise_for_status()
            return resp.json() if resp.content else {}
        except (httpx.HTTPError, ValueError):
            raise Problem(self.name + " 控制接口异常", 503, "control") from None

    async def inspect(self):
        self.sockets = await asyncio.to_thread(owned, self.proc.pid) if self.alive else set()
        missing = self.expected.keys() - self.sockets
        if missing:
            host, port, proto = sorted(missing)[0]
            name = self.expected[host, port, proto].replace("in", "入站 #")
            raise Problem(
                f"{self.name} {name} 端口 {port}/{proto.upper()} 未监听或归属异常", 409, "listener"
            )
        await self.request("version")

    async def start(self):
        args = await asyncio.to_thread(write_config, self.folder, self.config)
        try:
            self.proc = await asyncio.create_subprocess_exec(
                self.rt.binary,
                *args,
                cwd=self.folder,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError:
            (self.folder / "config.yaml").unlink(missing_ok=True)
            raise Problem(self.name + " 无法启动", 503, "launch_failed") from None
        marker = self.folder / "process.json"
        marker.write_text(json.dumps(identity(self.proc.pid)))
        marker.chmod(0o600)
        end = time.monotonic() + 3
        while True:
            try:
                await self.inspect()
                if self.key <= 0:
                    endpoints = [ep for ep in self.expected if ep[1] != self.port]
                    self.held = hold_listeners(self.proc.pid, endpoints)
                    if not self.held:
                        self.rt.h.events.write(
                            "instance",
                            self.name + " 系统不支持保留监听，退出至阻断期间存在端口接管风险",
                            True,
                        )
                return
            except Problem:
                if not self.alive or time.monotonic() > end:
                    raise
                await asyncio.sleep(0.05)

    async def stop(self):
        if self.alive:
            with suppress(ProcessLookupError):
                self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 4)
            except asyncio.TimeoutError:
                self.proc.kill()
                await asyncio.wait_for(self.proc.wait(), 3)
        for sock in self.held:
            sock.close()
        self.held.clear()
        if self.proc:
            (self.folder / "process.json").unlink(missing_ok=True)
            (self.folder / "config.yaml").unlink(missing_ok=True)
            # A later rollback may already be using this same work directory.
            self.proc = None
        self.rt.ports.reserved.discard(self.port)
        self.rt.ports.references.pop(self, None)


def provider(nodes, mapping, environment=None):
    return dict(
        **(environment or {}),
        listeners=[
            dict(
                name=f"node{k}", type="socks", listen=LOOP, port=mapping[k], udp=True, proxy=f"n{k}"
            )
            for k in nodes
        ],
        proxies=[{**n["params"], "name": f"n{k}"} for k, n in nodes.items()],
    )


def pooled_gateway(inputs, members, default, mapping):
    ids = sorted(members)
    return {
        "listeners": [dict(listener(i), proxy="pick") for i in inputs],
        "proxies": [
            dict(name=f"n{k}", type="socks5", server=LOOP, port=mapping[k], udp=True) for k in ids
        ],
        "proxy-groups": [
            {
                "name": "pick",
                "type": "select",
                "proxies": [f"n{k}" for k in ids] + ["REJECT"],
                "default-selected": f"n{default}",
            }
        ],
    }


class Gateway(Instance):
    """An explicit REJECT selection temporarily isolates a managed upstream."""

    counter = None
    blocked = None
    pending = None

    @property
    def pooled(self):
        return "proxy-groups" in self.config

    async def read_pick(self):
        for _ in range(2):
            try:
                target = (await self.request("proxies/pick")).get("now")
                if target == "REJECT":
                    return None
                if target in self.config["proxy-groups"][0]["proxies"]:
                    return int(target[1:])
            except Problem:
                continue
        self.current = None
        self.unknown = True
        raise Problem(f"{self.name} 选择未知", 503, "unknown")

    async def clear(self):
        try:
            await self.request("connections", "DELETE")
        except Problem:
            self.rt.h.events.write("connections", self.name + " 旧连接清理失败", True)
            return False
        self.rt.h.events.write("connections", self.name + " 已断开旧连接")
        return True

    async def inspect(self):
        await super().inspect()
        if self.pooled:
            self.current = await self.read_pick()
            if self.pending is not None:
                before, target = self.pending
                if self.current != before:
                    await self.clear()
                actual = f"#{self.current}" if self.current else "阻断"
                self.rt.h.events.write(
                    "switch",
                    f"{self.name} 切换复核，目标 #{target}，实际 {actual}",
                    self.current != target,
                    outbound_id=self.key,
                )
                self.pending = None
                if self.current is not None:
                    self.blocked = None
            if self.current is None and self.blocked is None:
                raise Problem(self.name + " 拒绝转发", 503, "blocked")

    async def start(self):
        if self.pooled:
            self.rt.ports.references[self] = {p["port"] for p in self.config["proxies"]}
        await super().start()
        if self.pooled and f"n{self.current}" != self.config["proxy-groups"][0]["default-selected"]:
            raise Problem(self.name + " 启动目标不符", 503, "wrong_target")

    async def select(self, target, cleanup=True):
        before = await self.read_pick()
        if before == target:
            self.current = before
            return True
        name = f"n{target}" if target is not None else "REJECT"
        with suppress(Problem):
            await self.request("proxies/pick", "PUT", json={"name": name})
        try:
            actual = await self.read_pick()
        except Problem:
            if cleanup:
                self.pending = (before, target)
            raise
        self.current = actual
        self.unknown = False
        if actual == before:
            raise Problem("切换失败，原选择和连接保留", 409, "switch_failed")
        ok = await self.clear() if cleanup else True
        if actual != target:
            raise Problem("实际选择与目标不符，请刷新", 409, "wrong_target")
        return ok
