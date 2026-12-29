import os
import shutil
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import application


@pytest.fixture
def tmp_path():
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(prefix="proxyhub-test-") as folder:
        yield Path(folder)


ORIGIN = {"origin": "http://testserver"}


def login(client):
    client.headers.update(ORIGIN)
    auth = client.post("/api/login", json=dict(username="admin", password="tianhe"))
    assert auth.status_code == 200
    client.headers["X-CSRF-Token"] = auth.json()["csrf_token"]
    client.headers["If-Match"] = client.get("/api/settings").headers["etag"]
    return client


@pytest.fixture
def client(tmp_path):
    with application(tmp_path) as app, TestClient(app) as client:
        yield login(client)


@pytest.fixture
def core(tmp_path):
    path = os.getenv("MIHOMO")
    if not path:
        pytest.skip("设置 MIHOMO 并在隔离网络运行")
    assert socket.if_nameindex() == [(1, "lo")], "use unshare -Urn"
    binary = tmp_path / "bin" / "mihomo"
    binary.parent.mkdir(mode=0o700)
    shutil.copy(Path(path).resolve(), binary)
    binary.chmod(0o700)
    return binary


def save(c, path, body=None, method="POST", status=None, confirm=False):
    if confirm:
        token = c.post("/api/impact", json=dict(method=method, path=path, body=body or {})).json()[
            "confirmation"
        ]
    r = c.request(
        method, "/api" + path, json=body, headers={"X-Confirmation": token} if confirm else {}
    )
    if status is not None:
        assert r.status_code == status
    else:
        assert r.is_success, (r.status_code, r.json().get("message"))
    if r.is_success and r.json().get("revision"):
        c.headers["If-Match"] = r.headers["etag"]
    return r.json()


def wait_task(c, result):
    import time

    for _ in range(300):
        current = c.get("/api/tasks/" + result["task_id"]).json()
        if current["result"]:
            return current["result"]
        time.sleep(0.05)
    raise TimeoutError


@pytest.fixture
def probes(core, tmp_path, monkeypatch):
    import errno
    import socketserver

    from verification import run as p

    monkeypatch.setattr(p, "BIN", str(core))
    monkeypatch.setattr(p, "root", tmp_path, raising=False)
    monkeypatch.setattr(p, "failures", [])
    # A free ephemeral TCP port can already be in use by UDP. Bind both
    # before starting either thread, so a rejected pair cannot leak a server.
    for _ in range(20):
        with p.Server((p.HOST, 0), p.Echo) as echo:
            try:
                udp = socketserver.ThreadingUDPServer(echo.server_address, p.Datagram)
            except OSError as exc:
                if exc.errno == errno.EADDRINUSE:
                    continue
                raise
            with udp:
                monkeypatch.setattr(p, "echo", p.serve(echo), raising=False)
                p.serve(udp)
                try:
                    yield p
                finally:
                    echo.shutdown()
                    udp.shutdown()
                return
    pytest.fail("无法为回显端分配同号 TCP/UDP 端口")


@pytest.fixture
def peers(probes, tmp_path, monkeypatch):
    import contextlib
    import ssl
    import subprocess

    import yaml

    p = probes
    cert, key = tmp_path / "test.pem", tmp_path / "test.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    monkeypatch.setattr(p, "tls", tls, raising=False)
    monkeypatch.setattr(p, "https_port", p.port(), raising=False)
    for k, v in (("hits", 0), ("status", 204), ("delay", 0)):
        monkeypatch.setattr(p, k, dict.fromkeys("AB", v), raising=False)
    with contextlib.ExitStack() as stack:
        nodes = []
        for name in "AB":
            peer = stack.enter_context(p.Server((p.HOST, 0), p.Peer))
            peer.node = name
            item = p.node(name, p.serve(peer))
            nodes.append(dict(yaml=yaml.safe_dump(item)))
            stack.callback(peer.shutdown)
        yield nodes


@pytest.fixture
def feed(peers, probes):
    import secrets
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Event

    import yaml

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            s = self.server
            s.agents.append(self.headers["User-Agent"])
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", s.redirect)
                self.end_headers()
                return
            self.send_response(s.code)
            self.send_header("Subscription-Userinfo", s.info)
            self.send_header("Content-Length", str(len(s.raw.encode())))
            self.end_headers()
            if s.hold:
                s.waiting.set()
                s.resume.wait(5)
                return
            self.wfile.write(s.raw.encode())

    with ThreadingHTTPServer((probes.HOST, 0), Handler) as s:
        s.socket = probes.tls.wrap_socket(s.socket, server_side=True)
        s.token = secrets.token_hex()
        s.base = f"https://{probes.HOST}:{probes.serve(s)}"
        s.url = s.base + "/" + s.token
        s.redirect = "/" + s.token
        s.agents = []
        s.code = 200
        s.hold = False
        s.waiting, s.resume = Event(), Event()
        s.info = f"upload=1; download=2; total=4096; expire={int(time.time()) + 86400}"
        s.nodes = [yaml.safe_load(node["yaml"]) for node in peers]
        s.raw = yaml.safe_dump(dict(proxies=s.nodes))
        try:
            yield s
        finally:
            s.resume.set()
            s.shutdown()


@pytest.fixture
def releases(tmp_path, monkeypatch):
    """Replay local release archives without allowing downloads in the test network."""
    import gzip

    from app.runtime import core as manager

    if not os.getenv("MIHOMO_OLD") or not os.getenv("MIHOMO"):
        pytest.skip("设置 MIHOMO_OLD、MIHOMO")
    assert socket.if_nameindex() == [(1, "lo")]
    paths = {}
    for tag, env in [("v1.19.35", "MIHOMO_OLD"), ("v1.19.36", "MIHOMO")]:
        path = tmp_path / (tag + ".gz")
        with open(os.environ[env], "rb") as src, gzip.open(path, "wb", compresslevel=1) as out:
            shutil.copyfileobj(src, out)
        paths[tag] = path

    async def release(requested):
        tag = requested or next(iter(paths))
        return tag, tag, manager.digest(paths[tag])

    async def download(url, dest):
        shutil.copyfile(paths[url], dest)

    monkeypatch.setattr(manager, "release", release)
    monkeypatch.setattr(manager, "download", download)
    return paths
