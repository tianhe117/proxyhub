"""T19. Run with an installed package in a fresh network namespace and local release files."""

import os
import secrets
import signal
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import yaml

from app.runtime import core


def replay():
    # Only substitute the two remote transport responses. Exercise real version
    # resolution, digest, executable checks, configuration, replacement and recovery.
    import json

    from app.main import main

    directory = Path(os.environ["RELEASES"])

    def handle(request):
        name = request.url.path.split("/")[-1]
        if name.startswith("mihomo-linux"):
            return httpx.Response(302, headers={"Location": "https://asset.test/" + name[-5:-3]})
        if request.url.host == "asset.test":
            return httpx.Response(200, content=(directory / (name + ".full")).read_bytes())
        tag = "36" if name == "latest" else name[-2:]
        return httpx.Response(200, json=json.loads((directory / (tag + ".json")).read_text()))

    original = httpx.AsyncClient

    def client(**kwargs):
        if kwargs.get("timeout") in (30, 45):
            kwargs["transport"] = httpx.MockTransport(handle)
        return original(**kwargs)

    core.httpx.AsyncClient = client
    main()


def verify(root):
    password = secrets.token_hex()
    origin = "http://192.0.2.1:8080"
    for attempt in range(2):
        command = (
            [sys.executable, __file__]
            if not attempt
            else [str(Path(sys.executable).with_name("proxyhub"))]
        )
        with (
            subprocess.Popen(
                command + ["--data-dir", root],
                cwd=root,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as proc,
            httpx.Client(base_url=origin, trust_env=False, timeout=10) as c,
        ):
            try:
                for _ in range(150):
                    try:
                        if c.get("/login").is_success:
                            break
                    except httpx.HTTPError:
                        pass
                    assert proc.poll() is None
                    time.sleep(0.05)
                c.headers["Origin"] = origin

                def call(path, body=None, method="POST"):
                    r = c.request(method, "/api/" + path, json=body)
                    r.raise_for_status()
                    c.headers["If-Match"] = r.headers["etag"]
                    return r.json()

                def login(pw):
                    c.headers["X-CSRF-Token"] = call("login", dict(username="admin", password=pw))[
                        "csrf_token"
                    ]

                def task(path, body=None):
                    payload = body or {}
                    if path != "service/start":
                        c.headers["X-Confirmation"] = call(
                            "impact", dict(path="/" + path, body=payload, method="POST")
                        )["confirmation"]
                    job = call(path, payload)
                    c.headers.pop("X-Confirmation", None)
                    for _ in range(200):
                        r = call("tasks/" + job["task_id"], method="GET")["result"]
                        if r:
                            assert r["status"] == "success", r.get("message")
                            return r
                        time.sleep(0.1)
                    raise TimeoutError

                if not attempt:
                    login("tianhe")
                    call(
                        "account",
                        dict(
                            username="admin",
                            current_password="tianhe",
                            new_password=password,
                            confirm_password=password,
                        ),
                        "PUT",
                    )
                    assert c.get("/api/session").status_code == 401
                login(password)
                if not attempt:
                    assert (
                        task("core/install", dict(target_version="v1.19.35"))["core"]["version"]
                        == "v1.19.35"
                    )
                    # Keep a real Provider running next to the DIRECT path to verify isolation.
                    params = dict(
                        name="local", type="socks5", server="127.0.0.1", port=18901, udp=True
                    )
                    call("nodes", dict(yaml=yaml.safe_dump(params)))
                    call("inbounds", dict(name="entry", port=7890, options=dict(udp=True)))
                    call("routes/1", dict(outbound_id=1), "PUT")
                    transfer()
                    assert task("core/upgrade")["core"]["version"] == "v1.19.36"
                    transfer()
                    assert task("core/downgrade")["core"]["version"] == "v1.19.35"
                    transfer()
                    task("service/stop")
                    assert not call("dashboard", method="GET")["inbounds"][0]["listening"]
                    task("service/start")
                assert call("dashboard", method="GET")["inbounds"][0]["listening"]
                transfer()
                configs = list(root.glob("runtime/*/*/config.yaml"))
                assert len(configs) == 2
                for cfg in configs:
                    config = yaml.safe_load(cfg.read_text())
                    if cfg.parent.name == "self":
                        entry = config["listeners"][0]
                        assert entry["listen"] == "127.0.0.1"
                        with socket.create_connection((entry["listen"], entry["port"]), timeout=2):
                            pass
                        with socket.socket() as sock:
                            assert sock.connect_ex(("192.0.2.1", entry["port"])) != 0
                    ctrl = config["external-controller"]
                    addr, port = ctrl.split(":")
                    assert addr == "127.0.0.1"
                    with socket.socket() as sock:
                        assert sock.connect_ex(("192.0.2.1", int(port))) != 0
                print("T19", attempt, "ok")
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGINT)
                    proc.wait(15)


def transfer():
    for addr in ["127.0.0.1", "192.0.2.1"]:
        with socket.create_connection((addr, 7890), timeout=2) as stream:
            stream.sendall(b"\x05\x01\x00")
            assert stream.recv(2, socket.MSG_WAITALL) == b"\x05\x00"
            dest = b"\x01" + socket.inet_aton("127.0.0.1") + (18900).to_bytes(2, "big")
            stream.sendall(b"\x05\x01\x00" + dest)
            assert stream.recv(10, socket.MSG_WAITALL)[1] == 0
            stream.sendall(b"T")
            assert stream.recv(1) == b"T"
        with socket.socket(type=socket.SOCK_DGRAM) as udp:
            udp.settimeout(2)
            udp.sendto(b"\0\0\0" + dest + b"U", (addr, 7890))
            assert udp.recv(128).endswith(b"U")


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        if isinstance(self.request, tuple):
            data, sock = self.request
            sock.sendto(data, self.client_address)
        else:
            self.request.sendall(self.request.recv(1))


if __name__ == "__main__":
    assert {name for _, name in socket.if_nameindex()} == {"lo", "trial0"}
    if "--data-dir" in sys.argv:
        replay()
    else:
        address = ("127.0.0.1", 18900)
        with (
            tempfile.TemporaryDirectory() as folder,
            socketserver.TCPServer(address, Echo) as tcp,
            socketserver.UDPServer(address, Echo) as udp,
        ):
            for server in [tcp, udp]:
                threading.Thread(target=server.serve_forever, daemon=True).start()
            verify(Path(folder))
