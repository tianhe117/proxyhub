import json
import secrets
import socket
import subprocess
import time
from ipaddress import ip_address
from pathlib import Path

from . import mihomo
from .mihomo import Problem
from .services import overlaps, read


def sockets(pid):
    proc = Path(f"/proc/{pid}")
    owned = set()
    for fd in (proc / "fd").iterdir():
        try:
            owned.add(str(fd.readlink()))
        except FileNotFoundError:
            continue
    result = set()
    for table in ("tcp", "tcp6", "udp", "udp6"):
        path = proc / "net" / table
        if not path.exists():
            continue
        for line in path.read_text().splitlines()[1:]:
            fields = line.split()
            if f"socket:[{fields[9]}]" not in owned or (
                table.startswith("tcp") and fields[3] != "0A"
            ):
                continue
            host, port = fields[1].split(":")
            raw = bytes.fromhex(host)
            addr = ip_address(
                b"".join(raw[i : i + 4][::-1] for i in range(0, len(raw), 4))
            )
            result.add(
                (
                    table[:3],
                    str(getattr(addr, "ipv4_mapped", None) or addr),
                    int(port, 16),
                )
            )
    return result


def missing(pid, listeners):
    active = sockets(pid)
    for entry in listeners:
        for proto in ["tcp", "udp"] if entry.get("udp") else ["tcp"]:
            host, port = entry["listen"], entry["port"]
            if (proto, host, port) in active:
                continue
            if host == "0.0.0.0" and (proto, "::", port) in active:
                continue
            return entry["name"], proto


class Runtime:
    def __init__(self, root, web, event, health):
        self.health = health
        self.root = root
        self.web = web
        self.folder = root / "runtime"
        self.marker = self.folder / "process.json"
        self.binary = root / "bin/mihomo"
        self.event = event
        self.proc = self.generation = self.operation = self.last_error = None
        self.running = False
        self.control_args = None
        self.orphan = False
        if self.marker.exists():
            try:
                record = json.loads(self.marker.read_bytes())
                if record.get("pid") and not Path(f"/proc/{record['pid']}").exists():
                    self.marker.unlink()
                else:
                    self.orphan = True
            except (OSError, ValueError, AttributeError):
                self.orphan = True
        if self.orphan:
            self.last_error = "无法确认旧内核已退出，请检查 runtime/process.json"

    def core(self):
        version, error = mihomo.probe(self.binary)
        previous = mihomo.probe(self.binary.with_suffix(".previous"))[0]
        return {
            "installed": bool(version),
            "version": version,
            "previous_version": previous,
            "error": error,
        }

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def require_running(self):
        if not self.running:
            raise Problem("请先启动内核", "state_conflict", 409)
        if not self.alive() or not self.control_args:
            raise Problem("内核进程不可用", "core_unavailable", 503)
        return self.control_args

    def stopped(self):
        if self.running or self.alive() or self.orphan:
            raise Problem("请先停止内核", "state_conflict", 409)

    def stop(self):
        self.running = False
        if self.orphan:
            raise Problem(self.last_error, "state_conflict", 409)
        # Only signal our unreaped direct child, never a PID from the marker.
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(2)
                except subprocess.TimeoutExpired:
                    raise Problem(
                        "停止失败，旧进程仍在运行", "state_conflict", 409
                    ) from None
        self.proc = self.control_args = self.generation = None
        self.marker.unlink(missing_ok=True)

    def start(self):
        self.stopped()
        if not self.core()["installed"]:
            raise Problem("请先安装可执行的 Mihomo 内核", "core_unavailable", 503)
        try:
            data = read(self.root, private=True)
        except ValueError:
            raise Problem("入站或节点配置无效", "invalid_config") from None
        if not data["routes"]:
            raise Problem("请先绑定路由", "state_conflict", 409)
        # settings.json may have changed since the inbound was saved.
        for item in data["inbounds"]:
            if (
                item["bound"]
                and item["port"] == self.web.port
                and overlaps(item["listen"], self.web.listen)
            ):
                raise Problem(
                    f"入站 #{item['id']} 与管理服务端口 {self.web.port} 冲突，请修改入站",
                    "port_conflict",
                    409,
                )
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            address = "127.0.0.1:" + str(s.getsockname()[1])
        secret = secrets.token_urlsafe()
        config = mihomo.generate(data, address, secret, self.health)
        path = self.folder / "config.yaml"
        previous = path.read_bytes() if path.exists() else None
        mihomo.check(self.root, config, path)
        work = self.folder / "core"
        record = {"binary": str(self.binary), "work": str(work)}
        try:
            mihomo.atomic(self.marker, json.dumps(record).encode())
            self.proc = subprocess.Popen(
                [self.binary, "-d", work, "-f", path],
                cwd=work,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            pid = self.proc.pid
            record.update(
                pid=pid,
                start=Path(f"/proc/{pid}/stat")
                .read_text()
                .rsplit(")", 1)[1]
                .split()[19],
            )
            mihomo.atomic(self.marker, json.dumps(record).encode())
            deadline = time.monotonic() + 4
            failure = Problem("内核控制接口未就绪", "core_unavailable", 503)
            while time.monotonic() < deadline:
                time.sleep(0.08)
                if not self.alive():
                    raise Problem("内核启动时退出", "core_unavailable", 503)
                try:
                    mihomo.control(address, secret, "/version")["version"]
                except (Problem, KeyError):
                    continue
                absent = missing(pid, config["listeners"])
                if not absent and self.alive():
                    mihomo.atomic(self.folder / "last-success.yaml", path.read_bytes())
                    self.control_args = address, secret
                    self.generation = secrets.token_hex(8)
                    self.running = True
                    return
                if absent:
                    name, proto = absent
                    item = next(i for i in data["inbounds"] if name == f"in-{i['id']}")
                    reason = f"入站 #{item['id']} {item['kind']} {item['listen']}:{item['port']} {proto.upper()} 未监听，请检查协议参数、地址或端口占用"
                    failure = Problem(
                        f"{item['name']} · {reason}",
                        "core_unavailable",
                        503,
                        log_message=reason,
                    )
            raise failure
        finally:
            if not self.running:
                self.stop()
                # Some invalid listener options pass -t but prevent binding.
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    mihomo.atomic(path, previous)

    def execute(self, action):
        self.operation = action
        try:
            if action in ("stop", "restart"):
                if not self.running and (action == "restart" or not self.alive()):
                    raise Problem("内核未运行", "state_conflict", 409)
                self.stop()
            if action in ("start", "restart"):
                self.start()
            self.last_error = None
            self.event(
                {"start": "内核已启动", "stop": "内核已停止", "restart": "内核已重启"}[
                    action
                ]
            )
        except (Problem, OSError) as exc:
            self.last_error = (
                str(exc)
                if isinstance(exc, Problem)
                else "内核文件或进程操作失败，请检查权限和磁盘空间"
            )
            if isinstance(exc, Problem):
                raise
            raise Problem(self.last_error, "core_unavailable", 503) from None
        finally:
            self.operation = None

    def status(self):
        generation = self.generation
        data = read(self.root)
        args = self.control_args
        control = None
        if args and self.alive():
            try:
                proxies = mihomo.control(*args, "/proxies")["proxies"]
                control = "ok"
                failed = set()
                for node in data["nodes"]:
                    key = node["id"]
                    proxy = proxies.get(f"node-{key}")
                    if not proxy:
                        control = "error"
                        continue
                    node.update(mihomo.health_result(proxy, self.health.url))
                    if node["health"] == "unavailable":
                        failed.add(key)
                for group in data["outbounds"]:
                    if group["inbound_ids"]:
                        group["all_unavailable"] = set(group["node_ids"]) <= failed
                        group["current_node_id"] = mihomo.current(
                            group, proxies.get(f"out-{group['id']}", {})
                        )
                        if group["current_node_id"] is None:
                            control = "error"
            except (Problem, KeyError, TypeError, AttributeError):
                control = "error"
        if generation != self.generation:
            return self.status()
        process = (
            "unknown"
            if self.orphan
            else "running"
            if self.alive()
            else "exited"
            if self.running
            else "stopped"
        )
        return data | {
            "management": "running" if self.running else "stopped",
            "process": process,
            "generation": generation,
            "control": control,
            "operation": self.operation,
            "last_error": self.last_error,
        }
