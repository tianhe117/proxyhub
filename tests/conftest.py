import os
import shutil
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import application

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
        c.headers["X-Confirmation"] = token
    r = c.request(method, "/api" + path, json=body)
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
    import socketserver

    from verification import run as p

    monkeypatch.setattr(p, "BIN", str(core))
    monkeypatch.setattr(p, "root", tmp_path, raising=False)
    monkeypatch.setattr(p, "failures", [])
    with p.Server((p.HOST, 0), p.Echo) as echo:
        monkeypatch.setattr(p, "echo", p.serve(echo), raising=False)
        with socketserver.ThreadingUDPServer((p.HOST, p.echo), p.Datagram) as udp:
            p.serve(udp)
            try:
                yield p
            finally:
                echo.shutdown()
                udp.shutdown()
