import socket
import uuid
from unittest.mock import patch

import pytest


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def inbound(c, kind="mixed", auth=None):
    item = {
        "name": kind,
        "kind": kind,
        "listen": "127.0.0.1",
        "port": port(),
        "auth": auth or {"users": []},
    }
    response = c.post("inbounds", json=item)
    assert response.status_code == 201, response.text
    return response.json()


def bind(c, i, group=None):
    target = {"kind": "direct"} if not group else {"kind": "outbound", "id": group}
    response = c.post("routes", json={"target": target, "inbound_id": i["id"]})
    assert response.status_code == 201, response.text


def start(c):
    result = c.post("runtime/start")
    assert result.status_code == 200, result.text
    return result.json()


def test_direct(gateway, tmp_path):
    c = gateway
    spare = inbound(c)
    entry = inbound(c)
    assert c.post("runtime/start").status_code == 409
    bind(c, entry)
    for kind, auth in [
        ("http", {"users": [{"username": "u", "password": "hidden"}]}),
        ("socks", {"users": []}),
        (
            "vmess",
            {"users": [{"username": "u", "uuid": str(uuid.uuid4()), "alterId": 0}]},
        ),
        ("shadowsocks", {"password": "hidden", "cipher": "aes-128-gcm"}),
    ]:
        bind(c, inbound(c, kind, auth))
    assert "hidden" not in c.get("inbounds").text
    assert start(c)["control"] == "ok"
    with pytest.raises(OSError):
        socket.create_connection((spare["listen"], spare["port"]), 1)
    with socket.socket() as target:
        target.bind(("127.0.0.1", 0))
        target.listen()
        target.settimeout(2)
        with socket.create_connection((entry["listen"], entry["port"]), 2) as client:
            addr = "127.0.0.1:" + str(target.getsockname()[1])
            client.sendall(f"CONNECT {addr} HTTP/1.1\r\nHost: {addr}\r\n\r\n".encode())
            assert b"200" in client.recv(1024)
            client.sendall(b"hello")
            with target.accept()[0] as peer:
                assert peer.recv(5) == b"hello"
    assert (
        c.patch("settings", json={"supervisor": {"interval_s": 5}}).status_code == 409
    )
    assert c.post("runtime/restart").status_code == 422
    assert c.post("runtime/restart", json={"confirm": True}).status_code == 200
    assert c.post("runtime/stop").status_code == 200
    path = tmp_path / "runtime/config.yaml"
    before = path.read_bytes()
    with patch("app.mihomo.generate", return_value={"proxies": [{"type": "invalid"}]}):
        assert c.post("runtime/start").status_code == 422
    assert before == path.read_bytes()
    with socket.socket() as busy:
        busy.bind((entry["listen"], entry["port"]))
        busy.listen()
        result = c.post("runtime/start")
        assert result.status_code == 503 and str(entry["port"]) in result.text
        assert c.get("status").json()["process"] == "stopped"
    assert path.read_bytes() == before
    assert before == (tmp_path / "runtime/last-success.yaml").read_bytes()


def test_routes(gateway):
    c = gateway
    item = inbound(c)
    body = {"name": "busy", "kind": "http", "listen": "0.0.0.0", "auth": {"users": []}}
    for p in (8080, item["port"]):
        assert c.post("inbounds", json=body | {"port": p}).status_code == 409
    bind(c, item)
    assert c.post("routes", json={"inbound_id": 1, "target": {}}).status_code == 422
    for action in ("cancel", "confirm"):
        preview = c.post(
            "deletions/preview", json={"resource": "inbounds", "id": 1}
        ).json()
        assert preview["removed_route_inbound_ids"] == [1]
        url = "previews/" + preview["preview_token"]
        if action == "cancel":
            assert c.delete(url).status_code == 204
            assert c.get("routes").json()["items"]
        else:
            assert c.post(url + "/confirm").status_code == 200
            assert not c.get("routes").json()["items"]
        assert c.post(url + "/confirm").status_code == 409


def test_auto_start(tmp_path):
    import os
    from pathlib import Path

    from fastapi.testclient import TestClient
    from test_foundation import api, signin

    from app.api import create_app
    from app.storage import initialize

    if not os.getenv("MIHOMO"):
        pytest.skip("requires MIHOMO")
    with initialize(tmp_path) as config:
        (tmp_path / "bin/mihomo").symlink_to(Path(os.environ["MIHOMO"]).resolve())
        for first in (True, False):
            with TestClient(
                create_app(tmp_path, config), headers={"origin": "http://testserver"}
            ) as c:
                signin(c)
                c.base_url = "http://testserver" + api + "/"
                if first:
                    bind(c, inbound(c))
                    start(c)
                    assert c.post("runtime/stop").status_code == 200
                else:
                    assert c.get("status").json()["management"] == "running"
        assert not (tmp_path / "runtime/process.json").exists()


def test_listener_failure_rolls_back(gateway, tmp_path):
    c = gateway
    entry = inbound(c)
    bind(c, entry)
    start(c)
    c.post("runtime/stop").raise_for_status()
    path = tmp_path / "runtime/config.yaml"
    before = path.read_bytes()
    bad = {
        "name": "private-label",
        "kind": "shadowsocks",
        "listen": entry["listen"],
        "port": entry["port"],
        "auth": {"cipher": "not-real", "password": "private-password"},
    }
    c.put("inbounds/1", json=bad).raise_for_status()
    count = len(c.get("events").json()["items"])
    result = c.post("runtime/start")
    assert result.status_code == 503 and "协议参数" in result.text
    assert (
        path.read_bytes()
        == (tmp_path / "runtime/last-success.yaml").read_bytes()
        == before
    )
    events = c.get("events").json()["items"]
    assert len(events) == count + 1 and "入站 #1" in events[0]["message"]
    assert "private-" not in (tmp_path / "logs/app.log").read_text()
