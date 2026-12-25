import json
import time
from contextlib import ExitStack, suppress
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Thread
from unittest.mock import patch

import pytest
from browser_subscriptions import certificate
from test_direct import bind, inbound, start
from test_manual import group, hit, node, selection, traffic, tunnel

from app.mihomo import Problem

URL = "https://127.0.0.1:4443/check"


class Proxy(StreamRequestHandler):
    def handle(self):
        with suppress(OSError):
            self.request.settimeout(30)
            peer = self.server
            check = b":4443 " in self.rfile.readline()
            while self.rfile.readline() not in (b"", b"\r\n"):
                pass
            if check:
                peer.hits += 1
            if not peer.code:
                return
            self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
            if check:
                with peer.tls.wrap_socket(self.request, server_side=True) as conn:
                    conn.recv(4096)
                    time.sleep(peer.delay)
                    conn.sendall(
                        f"HTTP/1.1 {peer.code} Test\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
                    )
            else:
                while self.rfile.read(1):
                    self.wfile.write(peer.tag)


@pytest.fixture
def peers(gateway, tmp_path, monkeypatch):
    cert, tls = certificate(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    with ExitStack() as stack:
        servers = []
        for tag in "ABCDE":
            p = stack.enter_context(ThreadingTCPServer(("127.0.0.1", 0), Proxy))
            p.tag, p.tls, p.hits, p.code, p.delay = (
                tag.encode(),
                tls,
                0,
                204,
                0.12 if tag == "A" else 0.01,
            )
            Thread(target=p.serve_forever, daemon=True).start()
            stack.callback(p.shutdown)
            servers.append(p)
            node(gateway, p.server_address[1])
        yield servers


def auto(c, ids):
    r = c.post("outbounds", json={"kind": "auto", "name": "Auto", "node_ids": ids})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def wait(c, condition):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = c.get("status").json()
        if condition(state):
            return state
        time.sleep(0.2)
    pytest.fail(str([(n["health"], n["delay_ms"]) for n in state["nodes"]]))


def settings(c, idle=True):
    health = {
        "url": URL,
        "expected_status": 204,
        "timeout_s": 1,
        "interval_s": 10,
        "check_when_idle": idle,
    }
    assert c.patch("settings", json={"health": health}).is_success


def test_fallback(gateway, peers, tmp_path):
    c = gateway
    a, b, d, unused, manual = peers
    settings(c)
    entries = [inbound(c) for _ in range(3)]
    for entry, target in zip(
        entries, [auto(c, [1, 2, 3]), auto(c, [1]), group(c, [1, 5])], strict=True
    ):
        bind(c, entry, target)
    auto(c, [4])
    assert c.post("nodes/test", json={"scope": "all"}).status_code == 409
    generation = start(c)["generation"]
    assert (
        c.post("nodes/test", json={"scope": "selected", "node_ids": []}).status_code
        == 422
    )
    assert c.post("nodes/test", json={"scope": "outbound"}).status_code == 422
    assert c.patch("settings", json={"health": {"timeout_s": 2}}).status_code == 409
    cfg = json.loads((tmp_path / "runtime/config.yaml").read_bytes())
    groups = cfg["proxy-groups"]
    assert len(groups) == 3 and groups[-1]["type"] == "select"
    for g in groups[:2]:
        assert (
            g["type"],
            g["url"],
            g["interval"],
            g["timeout"],
            g["expected-status"],
            g["lazy"],
        ) == ("fallback", URL, 10, 1000, 204, False)
    ready = wait(c, lambda s: all(n["health"] == "available" for n in s["nodes"][:3]))
    assert ready["nodes"][0]["delay_ms"] > ready["nodes"][1]["delay_ms"]
    assert traffic(entries) == b"AAA"
    assert (
        c.put("outbounds/1/selection", json=selection(ready, 1, 2)).status_code == 422
    )
    assert (
        c.put(
            "outbounds/1", json={"kind": "auto", "node_ids": [2, 1], "name": "A"}
        ).status_code
        == 409
    )
    with tunnel(entries[0]) as old, tunnel(entries[2]) as other:
        assert hit(old) == hit(other) == b"A"
        a.code = 0
        wait(
            c,
            lambda s: (
                s["outbounds"][0]["current_node_id"] == 2
                and s["outbounds"][1]["all_unavailable"]
            ),
        )
        assert traffic(entries[:1]) == b"B"
        assert unused.hits == manual.hits == 0 and b.hits >= 2

        def detect(ids):
            res = c.post("nodes/test", json={"scope": "selected", "node_ids": ids})
            assert res.is_success, res.text
            return res.json()["items"]

        b.code = 0
        assert detect([2])[0]["health"] == "unavailable"
        assert traffic(entries[:1]) == b"C"
        d.code = 0
        detect([3])
        assert c.get("outbounds/1").json()["all_unavailable"]
        with suppress(OSError):
            assert not traffic(entries[:1])
        b.code = d.code = 204
        detect([2, 3])
        assert traffic(entries[:1]) == b"B"
        a.code = 204
        wait(
            c,
            lambda s: (
                s["outbounds"][0]["current_node_id"] == 1
                and not s["outbounds"][1]["all_unavailable"]
            ),
        )
        assert traffic(entries) == b"AAA"
        assert hit(old) == hit(other) == b"A"
        assert c.post("runtime/disconnect", json={"confirm": False}).status_code == 422
        assert hit(old) == b"A"
        assert c.post("runtime/disconnect", json={"confirm": True}).status_code == 204
        for sock in (old, other):
            with suppress(ConnectionResetError, BrokenPipeError):
                assert sock.recv(1) == b""
        assert (
            c.get("status").json()["generation"] == generation
            and traffic(entries) == b"AAA"
        )
        a.code = 200
        result = detect([1, 1, 4])
        assert (
            len(result) == 2
            and result[0]["health"] == "unavailable"
            and result[1]["health"] == "available"
        )
        assert [g["current_node_id"] for g in c.get("status").json()["outbounds"]] == [
            2,
            1,
            1,
            None,
        ]
        assert c.get("nodes?health=unavailable").json()["items"][0]["id"] == 1
        assert c.post(
            "nodes/test", json={"scope": "outbound", "outbound_id": 3}
        ).is_success
        unused.delay = 2
        items = c.post("nodes/test", json={"scope": "all"}).json()["items"]
        assert items[3]["error"] == "检测超时" and items[4]["health"] == "available"
        with patch("app.mihomo.control", side_effect=Problem("unreachable")):
            state = c.get("status").json()
            assert (
                state["control"] == "error"
                and not state["outbounds"][0]["all_unavailable"]
            )
    assert all(n["health"] == "unknown" for n in c.post("runtime/stop").json()["nodes"])
    settings(c, False)
    assert c.put(
        "outbounds/1", json={"kind": "auto", "name": "Auto", "node_ids": [2, 1]}
    ).is_success
    a.code = 204
    start(c)
    wait(c, lambda s: s["nodes"][0]["health"] == "available")
    hits = b.hits
    time.sleep(11)
    assert b.hits == hits
    assert traffic(entries) == b"BAA"
    assert json.loads((tmp_path / "runtime/config.yaml").read_bytes())["proxy-groups"][
        0
    ]["lazy"]


def test_conversion(gateway):
    c = gateway
    node(c, 1080)
    node(c, 1081)
    g = group(c, [1, 2])
    bind(c, inbound(c), g)
    body = {"name": "A", "node_ids": [2, 1], "kind": "auto"}
    assert c.put("outbounds/1", json=body | {"default_node_id": 1}).status_code == 422
    assert c.put("outbounds/1", json=body).json()["default_node_id"] is None
    body["kind"] = "manual"
    result = c.put("outbounds/1", json=body).json()
    assert result["default_node_id"] == 2 and result["inbound_ids"] == [1]
