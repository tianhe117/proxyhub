import secrets
import time

import yaml
from conftest import login, save, wait_task
from fastapi.testclient import TestClient

from app.main import application
from app.models import Problem


def setup_network(c, peers):
    for body in peers:
        save(c, "/nodes", body)
    for name in ["M", "Control"]:
        save(c, "/outbounds", dict(name=name, node_ids=[1, 2]))
    for i, oid in enumerate((2, 2, 3), start=1):
        save(c, "/inbounds", dict(name=f"entry{i}", port=7890 + i, options={"udp": True}))
        save(c, f"/routes/{i}", dict(outbound_id=oid), "PUT")


def test_nodes(peers, client, probes):
    c = client
    rt = c.app.state.hub.rt
    for bad in ["[]", "a: 1\na: 2", "a: !!python/object:os {}", "name: X\n---\n{}"]:
        save(c, "/nodes", dict(yaml=bad), status=422)
    item = yaml.safe_load(peers[0]["yaml"])
    for patch in [
        {"type": "dns"},
        {"type": "bad-protocol"},
        {"dialer-proxy": "a"},
        {"plugin-opts": {"command": "x"}},
        {"ca": "/test"},
    ]:
        save(c, "/nodes", dict(yaml=yaml.safe_dump(item | patch)), status=422)
    assert not rt.live
    secret = secrets.token_hex()
    obj = item | {
        "server": "127.0.0.1",
        "port": probes.port(),
        "username": "test",
        "password": secret,
        "nested": {"values": [0, "012", True, 1.2, None]},
    }
    body = dict(yaml=yaml.safe_dump(obj))
    save(c, "/nodes/validate", body)
    save(c, "/nodes", body)
    assert yaml.safe_load(c.get("/api/nodes/1/yaml").json()["yaml"]) == obj
    assert set(rt.live) == {0}
    pid = rt.live[0].proc.pid
    save(c, "/nodes/1", dict(yaml=yaml.safe_dump(obj | {"name": "renamed"})), "PUT")
    assert rt.live[0].proc.pid == pid
    for path in ("nodes", "nodes/1", "dashboard", "logs/download"):
        assert secret not in c.get("/api/" + path).text
    save(c, "/nodes/1", method="DELETE")
    assert not rt.live


def test_transfer(peers, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    h = c.app.state.hub
    rt = h.rt
    ports = rt.mapping.copy()
    assert set(rt.live) == {0, 2, 3}
    assert len({i.folder for i in rt.live.values()}) == 3
    assert len({i.secret for i in rt.live.values()}) == 3
    assert all(
        all(addr == p.HOST for addr, port, proto in inst.expected if port >= 10000)
        for inst in rt.live.values()
    )
    for k, tag in enumerate("AB", 1):
        assert p.pair(dict(port=ports[k])) == tag * 2
    a, b, x = [dict(port=7890 + i) for i in (1, 2, 3)]
    assert p.pair(a) == "AA"
    sel = "/outbounds/2/selection"
    with p.tunnel(a) as one, p.tunnel(b) as two, p.tunnel(x) as control:
        assert [p.ping(s) for s in [one, two, control]] == list("AAA")
        pid = rt.live[2].proc.pid
        scope = save(c, "/impact", dict(path=sel, method="PUT", body=dict(node_id=2)))
        assert len(scope["affected"]["inbounds"]) == 2
        save(c, "/outbounds/2/move", dict(node_id=2, direction="up"))
        c.headers["X-Confirmation"] = scope["confirmation"]
        assert save(c, sel, dict(node_id=2), "PUT", 409)["code"] == "stale_confirmation"
        del c.headers["X-Confirmation"]
        save(c, sel, dict(node_id=1), "PUT", confirm=True)
        assert [p.ping(s) for s in [one, two, control]] == list("AAA")
        save(c, sel, dict(node_id=2), "PUT", confirm=True)
        assert rt.live[2].proc.pid == pid
        assert [p.ping(s) for s in [one, two, control]] == list("--A")
        assert [p.probe(s) for s in [a, b, x]] == list("BBA")
        assert [r["exit"]["current_node_id"] for r in c.get("/api/dashboard").json()["routes"]] == [
            2,
            2,
            1,
        ]
        save(c, "/nodes/2", peers[0], "PUT")
        assert rt.mapping == ports and rt.live[2].proc.pid == pid
        assert [p.probe(s) for s in [a, b, x]] == list("AAA")
        assert p.ping(control) == "-"
        save(c, "/nodes/2", peers[1], "PUT")
        assert p.probe(a) == "B"


def test_pool(peers, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    rt = c.app.state.hub.rt
    members = "/outbounds/2/members"
    pid = rt.live[3].proc.pid
    save(c, members, dict(node_ids=[1, 1]), "PUT", 422)
    save(c, members, dict(node_ids=[2]), "PUT")
    assert p.probe(dict(port=7891)) == "B"
    save(c, members, dict(node_ids=[]), "PUT")
    assert set(rt.live) == {0, 3}
    assert c.get("/api/routes").json()["items"][0]["exit"]["state"] == "empty"
    save(c, "/outbounds/2", method="DELETE", status=409)
    save(c, members, dict(node_ids=[1]), "PUT")
    assert rt.live[3].proc.pid == pid and p.probe(dict(port=7892)) == "A"
    wait_task(c, save(c, "/service/stop", {}, confirm=True))
    assert set(rt.live) == {0}
    for path in ["/nodes/1", "/outbounds/2", "/inbounds/1"]:
        assert save(c, path, method="DELETE", status=409)["references"]
    save(c, members, dict(node_ids=[]), "PUT")
    save(c, members, dict(node_ids=[1, 2]), "PUT")
    save(c, "/outbounds/2/selection", dict(node_id=2), "PUT")
    assert set(rt.live) == {0}
    wait_task(c, save(c, "/service/start", {}))
    assert p.probe(dict(port=7891)) == "B"
    save(c, "/routes/1", dict(outbound_id=1), "PUT")
    assert p.probe(dict(port=7891)) == "X" and p.probe(dict(port=7892)) == "B"
    save(c, "/routes/2", dict(outbound_id=None), "PUT")
    save(c, "/outbounds/2", method="DELETE")
    assert len(rt.mapping) == 2


def test_checks(peers, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    wait_task(c, save(c, "/service/stop", {}, confirm=True))
    health = c.get("/api/settings").json()["health"]
    health.update(url=f"https://127.0.0.1:{p.https_port}/check", timeout=1, max_concurrency=1)
    save(c, "/settings/health", health, "PUT")
    p.status["B"] = 503
    p.delay["A"] = 0.2
    task = save(c, "/checks", dict(scope="nodes", node_ids=[1, 1, 2]))
    time.sleep(0.05)
    assert [i["status"] for i in c.get("/api/tasks/" + task["task_id"]).json()["items"]] == [
        "running",
        "queued",
    ]
    result = wait_task(c, task)
    assert result["status"] == "partial" and len(result["errors"]) == 1
    assert p.hits == {"A": 1, "B": 1}
    assert "503" in c.get("/api/nodes/2").json()["health"]["reason"]
    p.status["B"] = 204
    p.delay["A"] = 1.2
    result = wait_task(c, save(c, "/checks", dict(scope="outbound", outbound_id=2)))
    assert "超时" in result["errors"][0]["health"]["reason"]
    p.delay["A"] = 0
    for body in [
        dict(scope="all"),
        dict(scope="source", source_id="self"),
        dict(scope="nodes", node_ids=[2]),
    ]:
        assert wait_task(c, save(c, "/checks", body))["status"] == "success"
    assert p.hits == {"A": 4, "B": 5}
    assert save(c, "/settings/health", health | dict(timeout=2), "PUT")["cleared"] == 2


def test_restart(peers, probes, tmp_path):
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        setup_network(c, peers)
        wait_task(c, save(c, "/service/stop", {}, confirm=True))
        save(c, "/outbounds/2/selection", dict(node_id=2), "PUT")
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        assert app.state.hub.rt.mapping[1] == 10000
        assert probes.probe(dict(port=7891)) == "B"


def test_switch_errors(peers, client, probes, monkeypatch):
    c, p = client, probes
    setup_network(c, peers)
    h = c.app.state.hub
    g = h.rt.live[2]
    path = "/outbounds/2/selection"
    request = g.request
    mode = "failed"
    pending = False

    async def inject(url, method="GET", **kwargs):
        nonlocal pending
        if method == "PUT":
            if mode == "failed":
                raise Problem("拒绝")
            pending = True
        if mode == "unknown" and pending and method == "GET":
            raise Problem("查询异常")
        if mode == "cleanup" and method == "DELETE":
            raise Problem("清理异常")
        return await request(url, method, **kwargs)

    monkeypatch.setattr(g, "request", inject)
    a = dict(port=7891)
    with p.tunnel(a) as s:
        assert p.ping(s) == "A"
        assert save(c, path, dict(node_id=2), "PUT", 409, True)["code"] == "switch_failed"
        assert p.ping(s) == "A"
        mode = "unknown"
        result = save(c, path, dict(node_id=2), "PUT", confirm=True)
        assert result["status"] == "unknown" and result["default_node_id"] == 1
        assert c.get("/api/outbounds/2").json()["current_node_id"] is None
        assert p.ping(s) == "A" and p.probe(a) == "B"
        mode = "ok"
        assert c.get("/api/outbounds/2").json()["current_node_id"] == 2
        assert p.ping(s) == "-"
    mode = "cleanup"
    with p.tunnel(a) as s:
        assert p.ping(s) == "B"
        result = save(c, path, dict(node_id=1), "PUT", confirm=True)
        assert result["status"] == "partial" and result["errors"][0]["code"] == "cleanup_failed"
        assert p.ping(s) == "B" and p.probe(a) == "A"
    mode = "ok"

    def fail(*args):
        raise OSError

    monkeypatch.setattr(type(h.net), "commit", fail)
    result = save(c, path, dict(node_id=2), "PUT", confirm=True)
    assert not result["saved"] and result["default_node_id"] == 1 and result["current_node_id"] == 2
    assert p.probe(a) == "B"


def test_rollback(peers, client, probes, monkeypatch):
    c, p = client, probes
    setup_network(c, peers)
    h = c.app.state.hub
    old = h.rt.live.copy()

    def fail(*args):
        raise OSError

    monkeypatch.setattr(type(h.net), "commit", fail)
    result = save(c, "/inbounds/1", dict(port=7900), "PATCH", 503)
    assert result["unrecovered"] == []
    assert h.rt.live[2] is not old[2] and h.rt.live[3] is old[3]
    assert p.probe(dict(port=7891)) == "A"
    assert (h.rt.live[2].folder / "process.json").exists()
    result = save(c, "/nodes/1", peers[1], "PUT", 503)
    assert result["unrecovered"] == []
    assert p.probe(dict(port=7891)) == "A"
    assert (h.rt.live[0].folder / "process.json").exists()


def test_late_result(peers, client, probes):
    c, p = client, probes
    save(c, "/nodes", peers[0])
    health = c.get("/api/settings").json()["health"]
    health.update(url=f"https://127.0.0.1:{p.https_port}/check")
    save(c, "/settings/health", health, "PUT")
    p.delay["A"] = 0.5
    task = save(c, "/checks", dict(scope="all"))
    for _ in range(100):
        if p.hits["A"]:
            break
        time.sleep(0.01)
    assert p.hits["A"] == 1
    save(c, "/settings/health", health | dict(timeout=1), "PUT")
    assert wait_task(c, task)["errors"][0]["status"] == "unknown"
    assert c.get("/api/nodes/1").json()["health"]["time"] is None


def test_provider_exit(peers, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    h = c.app.state.hub
    a = dict(port=7891)
    assert p.probe(a) == "A"
    pid = h.rt.live[2].proc.pid
    import os
    import signal

    os.kill(h.rt.live[0].proc.pid, signal.SIGTERM)
    for _ in range(100):
        if h.rt.live[2].blocked:
            break
        time.sleep(0.02)
    out = c.get("/api/outbounds/2").json()
    assert out["state"] == "blocked" and out["current_node_id"] is None
    assert out["default_node_id"] == 1 and p.probe(a) == "-"
    save(c, "/nodes/1", peers[1], "PUT")
    assert p.probe(a) == "B" and h.rt.live[2].proc.pid == pid


def test_confirmation_binding_and_epoch(peers, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    sel = "/outbounds/2/selection"
    body = dict(node_id=2)

    def issue():
        return save(c, "/impact", dict(method="PUT", path=sel, body=body))["confirmation"]

    old = issue()
    save(c, "/routes/1", dict(outbound_id=1), "PUT")
    c.headers["X-Confirmation"] = old
    assert save(c, sel, body, "PUT", 409)["code"] == "stale_confirmation"
    del c.headers["X-Confirmation"]
    old = issue()
    wait_task(c, save(c, "/service/stop", {}, confirm=True))
    wait_task(c, save(c, "/service/start", {}))
    c.headers["X-Confirmation"] = old
    assert save(c, sel, body, "PUT", 409)["code"] == "stale_confirmation"
    del c.headers["X-Confirmation"]
    assert p.probe(dict(port=7892)) == "A"
    members = "/outbounds/2/members"
    only_default = dict(node_ids=[1, 2], default_node_id=2)
    save(c, members, only_default, "PUT", 409)
    save(c, members, only_default, "PUT", confirm=True)
    assert p.probe(dict(port=7892)) == "B"
