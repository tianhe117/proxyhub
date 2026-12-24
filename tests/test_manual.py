import json
import socket
from contextlib import ExitStack
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Thread
from unittest.mock import patch

import pytest
from test_direct import bind, inbound, start

from app.mihomo import Problem, switch
from app.nodes import parse
from app.storage import database


class Marker(StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        if not self.rfile.readline().startswith(b"CONNECT "):
            return
        while self.rfile.readline() not in (b"", b"\r\n"):
            pass
        self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
        while self.rfile.read(1):
            self.wfile.write(self.server.tag)


def tunnel(entry):
    s = socket.create_connection((entry["listen"], entry["port"]), 3)
    s.sendall(b"CONNECT example.org:443 HTTP/1.1\r\nHost: example.org:443\r\n\r\n")
    assert b"200" in s.recv(1024)
    return s


def hit(s):
    s.sendall(b"x")
    return s.recv(1)


def traffic(entries):
    result = b""
    for entry in entries:
        with tunnel(entry) as client:
            result += hit(client)
    return result


def node(c, port):
    text = f"{{name: on, type: http, server: 127.0.0.1, port: {port}, headers: {{X-Test: no}}}}"
    response = c.post("nodes", json={"yaml": text})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def group(c, ids):
    response = c.post("outbounds", json={"name": "manual", "node_ids": ids})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def selection(state, key, node_id):
    group = next(g for g in state["outbounds"] if g["id"] == key)
    return {
        "node_id": node_id,
        "generation": state["generation"],
        "inbound_ids": group["inbound_ids"],
    }


def test_shared(gateway, tmp_path):
    c = gateway
    with ExitStack() as stack:
        ids = []
        for tag in (b"A", b"B"):
            server = stack.enter_context(ThreadingTCPServer(("127.0.0.1", 0), Marker))
            server.tag = tag
            Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
            ids.append(node(c, server.server_address[1]))
        shared, other, idle = [group(c, ids) for _ in range(3)]
        entries = [inbound(c) for _ in range(3)]
        for entry, target in zip(entries, [shared, shared, other], strict=True):
            bind(c, entry, target)
        state = start(c)
        assert [g["current_node_id"] for g in state["outbounds"]] == [1, 1, None]
        assert traffic(entries) == b"AAA"
        assert (
            c.put("outbounds/1", json={"name": "x", "node_ids": [2, 1]}).status_code
            == 409
        )
        with tunnel(entries[0]) as old:
            assert hit(old) == b"A"
            result = c.put(
                f"outbounds/{shared}/selection", json=selection(state, shared, 2)
            )
            assert result.json()["applied"], result.text
            assert traffic(entries) == b"BBA"
            assert hit(old) == b"A"
        assert not c.put(
            f"outbounds/{idle}/selection", json=selection(state, idle, 2)
        ).json()["applied"]
        assert state["generation"] == c.get("status").json()["generation"]
        assert c.post("runtime/restart", json={"confirm": True}).status_code == 200
        assert traffic(entries) == b"BBA"
        with database(tmp_path) as db:
            db.execute(
                "CREATE TRIGGER fail BEFORE UPDATE ON outbound BEGIN SELECT RAISE(ABORT,'fault'); END"
            )
        result = c.put(
            "outbounds/1/selection", json=selection(c.get("status").json(), shared, 1)
        )
        assert result.status_code == 500
        error = result.json()["error"]
        assert error["applied"] and not error["persisted"]
        assert error["current_node_id"] == 1 and error["default_node_id"] == 2
        assert traffic(entries) == b"AAA"
        assert c.post("runtime/stop").status_code == 200


def test_parser(gateway):
    c = gateway
    node(c, 8081)
    assert "yaml" not in c.get("nodes/1").json()
    detail = c.get("nodes/1?include_yaml=true")
    assert detail.headers["cache-control"] == "no-store"
    obj = parse(detail.json()["yaml"])
    assert obj["name"] == "on" and obj["headers"] == {"X-Test": "no"}
    for text in [
        "[]",
        "foo: !invalid hi",
        "name: x\nname: y",
        "a: &a [*a]",
        "---\n{}\n---\n{}",
    ] + [
        json.dumps(obj | change)
        for change in (
            {"type": "direct"},
            {"type": "bad"},
            {"port": 0},
            {"port": 65536},
            {"port": True},
            {"nested": {"dialer-proxy": "g"}},
            {"nested": {"command": "x"}},
        )
    ]:
        result = c.put("nodes/1", json={"yaml": text})
        assert result.status_code == 422, result.text
    assert c.get("nodes/1?include_yaml=true").json() == detail.json()


def test_cascade(gateway, tmp_path):
    c = gateway
    a, b = node(c, 8081), node(c, 8082)
    x, y = group(c, [a, b]), group(c, [a])
    for target in (x, y, y, None):
        bind(c, inbound(c), target)
    for ids in ([], [a, a], [999]):
        assert (
            c.put("outbounds/1", json={"name": "test", "node_ids": ids}).status_code
            == 422
        )

    def preview():
        return c.post("deletions/preview", json={"resource": "nodes", "id": a}).json()

    def confirm(p):
        return c.post("previews/" + p["preview_token"] + "/confirm")

    old = preview()
    assert (
        c.put("outbounds/1", json={"name": "test", "node_ids": [b, a]}).json()[
            "default_node_id"
        ]
        == a
    )
    assert confirm(old).status_code == 409
    edit = c.put("outbounds/1", json={"name": "test", "node_ids": [b]}).json()
    assert edit["default_changes"] == [{"outbound_id": x, "from": a, "to": b}]
    assert c.delete("previews/" + edit["preview_token"]).status_code == 204
    before = c.get("status").json()
    plan = preview()
    assert "自建 #1" in plan["summary"] and "删除出站" in plan["summary"]
    assert f"→ manual #{y}" in plan["summary"]
    assert plan["removed_outbound_ids"] == [y] and plan[
        "removed_route_inbound_ids"
    ] == [2, 3]
    assert plan["default_changes"] == edit["default_changes"]
    with database(tmp_path) as db:
        db.execute(
            "CREATE TRIGGER fail BEFORE DELETE ON node BEGIN SELECT RAISE(ABORT,'fault'); END"
        )
    assert confirm(plan).status_code == 500
    assert c.get("status").json() == before
    with database(tmp_path) as db:
        db.execute("DROP TRIGGER fail")
    assert confirm(preview()).status_code == 200
    log = c.get("events").json()["items"][0]["message"]
    assert "删除节点 #1" in log and "出站 1 个" in log and "路由 2 条" in log
    after = c.get("status").json()
    assert len(after["inbounds"]) == 4 and len(after["routes"]) == 2
    assert (
        len(after["outbounds"]) == 1 and after["outbounds"][0]["default_node_id"] == b
    )


def test_emoji():
    item = {"name": "🇯🇵 日本", "type": "http", "server": "localhost", "port": 8888}
    assert parse(json.dumps(item)) == item


def test_uncertain():
    target = {"id": 1, "node_ids": [1, 2], "default_node_id": 1}
    with patch(
        "app.mihomo.control", side_effect=[Problem("timeout"), {"now": "node-2"}]
    ):
        switch((), target, 2)
    for effects, expected in [
        ([False], False),
        ([Problem("timeout"), Problem("timeout")], None),
    ]:
        with (
            patch("app.mihomo.control", side_effect=effects),
            pytest.raises(Problem) as error,
        ):
            switch((), target, 2)
        assert error.value.error["applied"] is expected


def test_pool_edit_and_filters(gateway, tmp_path):
    c = gateway
    a, b = node(c, 8090), node(c, 8091)
    group(c, [a, b])
    assert c.get("nodes?name=ON&source=custom&protocol=http&health=unknown").json()[
        "items"
    ]
    assert not c.get("nodes?protocol=socks5").json()["items"]
    assert (
        c.put(
            "outbounds/1/selection", json=selection(c.get("status").json(), 1, b)
        ).json()["current_node_id"]
        is None
    )

    def preview():
        result = c.put("outbounds/1", json={"name": "test", "node_ids": [a]}).json()
        return "previews/" + result["preview_token"] + "/confirm"

    path = preview()
    with patch("app.services.time.monotonic", return_value=10**12):
        assert c.post(path).status_code == 409
    path = preview()
    (tmp_path / "bin/mihomo").rename(tmp_path / "bin/test")
    assert c.post(path).status_code == 409
    assert c.post(preview()).status_code == 200
    assert c.get("outbounds/1").json()["default_node_id"] == a
    assert len(c.get("nodes").json()["items"]) == 2


def test_stale_selection(gateway):
    c = gateway
    key = group(c, [node(c, 8081), node(c, 8082)])
    bind(c, inbound(c), key)
    old = selection(c.get("status").json(), key, 2)
    url = f"outbounds/{key}/selection"
    bind(c, inbound(c), key)
    assert c.put(url, json=old).status_code == 409
    stopped = selection(c.get("status").json(), key, 2)
    running = start(c)
    assert c.put(url, json=stopped).status_code == 409
    assert c.post("runtime/restart", json={"confirm": True}).status_code == 200
    assert c.put(url, json=selection(running, key, 2)).status_code == 409
    group_now = c.get(f"outbounds/{key}").json()
    assert group_now["current_node_id"] == group_now["default_node_id"] == 1


def test_yaml_roundtrip(gateway, tmp_path):
    c = gateway
    item = {
        "type": "http",
        "name": "1e3",
        "password": "1.2e3",
        "username": "no",
        "server": "127.0.0.1",
        "port": "1081",
        "headers": {"File": "on", "Proxy": "3E5", "Command": "true"},
    }
    assert c.post("nodes", json={"yaml": json.dumps(item)}).status_code == 201
    text = c.get("nodes/1?include_yaml=true").json()["yaml"]
    assert c.put("nodes/1", json={"yaml": text}).status_code == 200
    with database(tmp_path) as db:
        name, params = db.execute("SELECT name,params_json FROM node").fetchone()
    assert {"name": name, **json.loads(params)} == item
    item["nested"] = {"command": "x"}
    assert c.post("nodes/validate", json={"yaml": json.dumps(item)}).status_code == 422
