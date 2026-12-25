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
