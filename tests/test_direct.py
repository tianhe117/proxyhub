import contextlib
import secrets
import socket

from conftest import save, wait_task

from app.runtime.ports import Allocator, available


def test_config(client):
    c = client
    for port in (1, 9999):
        item = save(c, "/inbounds", dict(name="a", port=port))["item"]
        assert not item["listening"] and item["protocol"] == "mixed"
        assert item["options"]["udp"] is False
    for port in [0, 10000]:
        save(c, "/inbounds", dict(name="a", port=port), status=422)
    for port, code in [(8080, "web_port"), (1, "duplicate_port")]:
        assert save(c, "/inbounds", dict(name="a", port=port), status=409)["code"] == code
    save(c, "/routes/1", dict(outbound_id=1), "PUT")
    assert save(c, "/inbounds/1", method="DELETE", status=409)["references"][0]["id"] == 1
    assert c.get("/api/dashboard").json()["service_state"] == "no_core"
    save(c, "/routes/1", dict(outbound_id=None), "PUT")
    save(c, "/inbounds/1", method="DELETE")


def test_udp_defaults(client):
    for port, protocol in enumerate(("mixed", "socks5", "shadowsocks"), 7890):
        opts = {"password": secrets.token_hex()} if protocol == "shadowsocks" else {}
        body = dict(name=protocol, protocol=protocol, port=port, options=opts)
        item = save(client, "/inbounds", body)["item"]
        assert item["options"]["udp"] is False
        path = f"/inbounds/{item['id']}"
        save(client, path, {"options": {"udp": True}}, "PATCH")
        renamed = save(client, path, {"name": "edited"}, "PATCH")["item"]
        assert renamed["options"]["udp"] is True


def test_ports(core):
    a = Allocator(8080)
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 10000))
        sock.listen()
        assert a.take() == 10001
        a.cursor = 65535
        assert a.take() == 65535
        a.references[1] = {10002}
        assert a.take() == 10003
    a.reserved = set(range(10000, 65536))
    import pytest

    from app.models import Problem

    with pytest.raises(Problem, match="耗尽"):
        a.take()


def test_protocols(probes, client, monkeypatch):
    p = probes
    c = client
    rt = c.app.state.hub.rt
    assert c.get("/api/core").json()["version"] == "v1.19.36"
    real_core = p.core

    def add(li):
        proto = {"socks": "socks5"}.get(li["type"], li["type"])
        opts = {}
        if proto == "vmess":
            u = li["users"][0]
            opts = dict(uuid=u["uuid"], alter_id=u["alterId"])
            if "ws-path" in li:
                opts.update(network="ws", ws_path=li["ws-path"])
        elif proto == "shadowsocks":
            opts = dict(cipher=li["cipher"], password=li["password"])
        elif li.get("users"):
            opts = dict(auth="set", **li["users"][0])
        if proto in ("mixed", "socks5", "shadowsocks"):
            opts["udp"] = li["udp"]
        item = save(
            c, "/inbounds", dict(name=li["name"], protocol=proto, port=li["port"], options=opts)
        )["item"]
        return item["id"]

    @contextlib.contextmanager
    def managed(folder, cfg):
        if folder == "client":
            with real_core(folder, cfg) as ctrl:
                yield ctrl
            return
        if folder == "busy":
            key = add(cfg["listeners"][0])
            result = save(c, f"/routes/{key}", dict(outbound_id=1), "PUT", 409)
            assert str(cfg["listeners"][0]["port"]) in result["message"]
            assert c.get("/api/session").is_success
            yield None
            return
        ids = [add(li) for li in cfg["listeners"]]
        for key in ids:
            save(c, f"/routes/{key}", dict(outbound_id=1), "PUT")
        dash = c.get("/api/dashboard").json()
        assert all(r["listening"] and r["exit"]["state"] == "direct" for r in dash["routes"])
        assert p.SECRET not in str(dash)
        pid = rt.live[1].proc.pid
        save(c, "/inbounds/1", {"name": "改名"}, "PATCH")
        assert rt.live[1].proc.pid == pid
        yield None
        for key in ids:
            save(c, f"/routes/{key}", dict(outbound_id=None), "PUT")
        assert not rt.live
        for li in cfg["listeners"]:
            assert available("0.0.0.0", li["port"])

    monkeypatch.setattr(p, "core", managed)
    # Exercise 04's protocol clients, replacing only the Gateway with the formal API.
    p.direct(include_conflicts=False)
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        li = p.public("busy", "mixed", udp=True)
        with socket.socket(type=kind) as sock:
            sock.bind(("0.0.0.0", li["port"]))
            if kind == socket.SOCK_STREAM:
                sock.listen()
            with managed("busy", dict(listeners=[li])):
                pass
    assert not p.failures


def test_service(core, client):
    c = client
    key = save(c, "/inbounds", dict(name="M", port=7890, options={"udp": True}))["id"]
    save(c, f"/routes/{key}", dict(outbound_id=1), "PUT")
    stop = wait_task(c, save(c, "/service/stop", {}, confirm=True))
    assert stop["status"] == "success" and available("0.0.0.0", 7890)
    save(c, "/inbounds/1", dict(port=7891), "PATCH")
    assert available("0.0.0.0", 7891)
    with socket.socket(type=socket.SOCK_DGRAM) as udp:
        udp.bind(("0.0.0.0", 7891))
        result = wait_task(c, save(c, "/service/start", {}))
        assert result["status"] == "partial" and "7891/UDP" in str(result["errors"])
    assert wait_task(c, save(c, "/service/start", {}))["gateways"] == 1
    assert not available("0.0.0.0", 7891)


def test_change_udp_conflict(core, client):
    c = client
    save(c, "/inbounds", dict(name="M", port=7891))
    save(c, "/routes/1", dict(outbound_id=1), "PUT")
    pid = c.app.state.hub.rt.live[1].proc.pid
    with socket.socket(type=socket.SOCK_DGRAM) as udp:
        udp.bind(("0.0.0.0", 7891))
        assert "UDP" in save(c, "/inbounds/1", dict(options={"udp": True}), "PATCH", 409)["message"]
        assert c.app.state.hub.rt.live[1].proc.pid == pid


def test_route_bind_errors(core, client, monkeypatch):
    import errno

    c = client
    save(c, "/inbounds", dict(name="existing", port=8888))
    save(c, "/routes/1", dict(outbound_id=1), "PUT")
    gateway = c.app.state.hub.rt.live[1]
    save(
        c,
        "/inbounds",
        dict(
            name="new", protocol="shadowsocks", port=888, options={"password": secrets.token_hex()}
        ),
    )
    original = socket.socket.bind
    for number, code, status in [
        (errno.EACCES, "port_permission", 409),
        (errno.EPERM, "port_permission", 409),
        (errno.EADDRINUSE, "port_conflict", 409),
        (errno.ENOBUFS, "bind_failed", 503),
    ]:

        def fail(sock, address):
            if address == ("0.0.0.0", 888):
                raise OSError(number, "private OS detail")
            return original(sock, address)

        with monkeypatch.context() as m:
            m.setattr(socket.socket, "bind", fail)
            error = save(c, "/routes/2", dict(outbound_id=1), "PUT", status)
        assert error["code"] == code and "888/TCP" in error["message"]
        assert ("占用" in error["message"]) == (number == errno.EADDRINUSE)
        assert "private OS detail" not in error["message"]
        if code == "port_permission":
            assert "权限不足" in error["message"] and "1024～9999" in error["message"]
        assert gateway.alive and c.get("/api/inbounds/2").json()["outbound_id"] is None
    save(c, "/inbounds/2", dict(port=8889), "PATCH")
    save(c, "/routes/2", dict(outbound_id=1), "PUT")
    assert c.get("/api/inbounds/2").json()["listening"]
