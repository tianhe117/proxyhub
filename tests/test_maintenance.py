import gzip
import socket
import time
from threading import Event

import pytest
from conftest import login, save, wait_task
from fastapi.testclient import TestClient
from test_manual import setup_network

from app.main import application
from app.models import Problem
from app.runtime import core
from app.runtime.mihomo import Gateway

OLD, NEW = "v1.19.35", "v1.19.36"


def action(c, path, body=None):
    return wait_task(c, save(c, path, body or {}, confirm=True))


def until(check):
    for _ in range(200):
        if check():
            return
        time.sleep(0.025)
    raise TimeoutError


def test_restart(peers, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    h = c.app.state.hub
    rt = h.rt
    mapping = rt.mapping.copy()
    old = rt.live.copy()
    entry = dict(port=7891)
    path = "/service/restart-all"
    save(c, path, {}, status=409)
    with p.tunnel(entry) as stream:
        assert p.ping(stream) == "A"
        result = action(c, path)
        assert result["status"] == "success"
        assert p.ping(stream) == "-"
    assert set(old) == set(rt.live) and all(not i.alive for i in old.values())
    assert rt.mapping == mapping and p.pair(entry) == "AA"
    assert c.get("/api/session").is_success
    action(c, "/service/stop")
    provider = rt.live[0]
    result = action(c, path)
    assert result["instances"] == [0] and not result["service_enabled"]
    assert not provider.alive and rt.mapping == mapping and p.probe(entry) == "-"


def test_guard(peers, probes, tmp_path):
    (tmp_path / "config.yaml").write_text("supervisor: {interval: 1}")
    with application(tmp_path) as app, TestClient(app) as c:
        setup_network(login(c), peers)
        rt = app.state.hub.rt
        entry = dict(port=7891)
        for k in (2, 2, 0):
            inst = rt.live[k]
            c.portal.call(inst.proc.terminate)
            until(lambda: k in rt.live and inst is not rt.live[k])
            assert c.get("/api/dashboard").json()["service_state"] == "running"
            assert probes.probe(entry) == "A"
        action(c, "/service/stop")
        time.sleep(1.2)
        assert set(rt.live) == {0} and not rt.recovery


def test_recovery_busy(peers, client, probes):
    c = client
    setup_network(c, peers)
    rt = c.app.state.hub.rt

    async def tick():
        async with rt.h.lock:
            await rt.recover_once()
            await rt.observe()

    c.portal.call(rt.live[0].proc.kill)
    until(lambda: 0 in rt.recovery)
    with socket.socket() as sock:
        # Earlier tests may leave TIME_WAIT connections on this loopback port.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", rt.mapping[1]))
        sock.listen()
        c.portal.call(tick)
        assert "停止重试" in rt.errors[0]
        assert probes.probe(dict(port=7891)) == "-"
    c.portal.call(tick)
    assert 0 not in rt.live
    assert action(c, "/service/restart-all")["status"] == "success"


@pytest.mark.parametrize("enabled", [False, True])
def test_install(releases, client, enabled):
    c = client
    save(c, "/inbounds", dict(port=7890, name="entry"))
    save(c, "/routes/1", dict(outbound_id=1), "PUT")
    if not enabled:
        action(c, "/service/stop")
    result = action(c, "/core/install")
    assert result["status"] == "success", result
    assert result["core"]["version"] == OLD and result["gateways"] == int(enabled)
    assert c.get("/api/dashboard").json()["routes"][0]["listening"] == enabled


def test_upgrade(releases, peers, tmp_path, probes, monkeypatch):
    binary = tmp_path / "bin/mihomo"
    binary.unlink()
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        assert action(c, "/core/install")["status"] == "success"
        setup_network(c, peers)
        rt = app.state.hub.rt
        mapping = rt.mapping.copy()
        entry = dict(port=7891)
        assert probes.probe(entry) == "A"
        real = Gateway.start

        async def fail(gw):
            if gw.key == 3:
                raise Problem("故障注入")
            await real(gw)

        with monkeypatch.context() as m:
            m.setattr(Gateway, "start", fail)
            r = action(c, "/core/upgrade", dict(target_version=NEW))
            assert r["status"] == "partial" and "Gateway #3" in r["message"], r
        assert r["core"]["version"] == NEW and r["core"]["previous_version"] == OLD
        assert rt.mapping == mapping and probes.probe(entry) == "A"
        save(c, "/inbounds/1", dict(name="changed"), "PATCH")
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        real_replace = core.replace

        def interrupted(*args):
            real_replace(*args)
            raise OSError

        with monkeypatch.context() as m:
            m.setattr(core, "replace", interrupted)
            r = action(c, "/core/downgrade")
            assert r["status"] == "failed" and r["core"]["version"] == NEW
            assert r["core"]["previous_version"] == OLD and probes.probe(entry) == "A"
        r = action(c, "/core/downgrade")
        assert r["status"] == "success" and r["core"]["version"] == OLD
        assert not r["core"]["previous_version"] and list(binary.parent.iterdir()) == [binary]
        assert probes.probe(entry) == "A" and c.get("/api/inbounds/1").json()["name"] == "changed"
        assert "降级" in c.get("/api/logs/download").text


def test_stale_download(releases, client, monkeypatch):
    import asyncio

    c = client
    go = Event()
    real = core.download

    async def delayed(*args):
        await asyncio.to_thread(go.wait, 6)
        await real(*args)

    monkeypatch.setattr(core, "download", delayed)
    path = "/core/install"
    job = save(c, path, {}, confirm=True)
    save(c, path, {}, status=409)
    action(c, "/service/stop")
    go.set()
    assert wait_task(c, job)["status"] == "failed"
    assert not c.get("/api/core").json()["installed"]


def test_integrity(tmp_path):
    archive = tmp_path / "test.gz"
    archive.write_bytes(gzip.compress(b"invalid"))
    dest = tmp_path / "binary"
    with pytest.raises(Problem, match="SHA-256"):
        core.unpack(archive, dest, "0" * 64, True)
    with pytest.raises(Problem, match="平台"):
        core.unpack(archive, dest, core.digest(archive), True)
    with pytest.raises(ValueError):
        core.release_info(dict(tag_name="../bad"), None)


def test_interruption(tmp_path):
    binary = tmp_path / "mihomo"
    binary.write_bytes(b"current")
    candidate = tmp_path / "new"
    candidate.write_bytes(b"new")
    core.replace(tmp_path, candidate, True)
    assert core.recover(tmp_path) and binary.read_bytes() == b"current"
    assert list(tmp_path.iterdir()) == [binary]


def test_exit_window(peers, client, probes):
    import asyncio

    from app.runtime.ports import can_bind

    c = client
    setup_network(c, peers)
    rt = c.app.state.hub.rt
    inst = rt.live[0]
    if not inst.held:
        pytest.skip("系统未开放对自有子进程的 pidfd_getfd")

    async def interrupt():
        async with rt.h.lock:
            inst.proc.kill()
            await asyncio.wait_for(inst.proc.wait(), 3)
            for proto in ["tcp", "udp"]:
                assert not can_bind("127.0.0.1", rt.mapping[1], proto)

    c.portal.call(interrupt)
    until(lambda: 0 in rt.recovery)
    assert not inst.held and probes.probe(dict(port=7891)) == "-"


def test_udp_restarts(peers, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    rt = c.app.state.hub.rt
    entry = dict(port=7891)
    for members, default in [([1, 2], 1), ([1, 2], 2), ([1], 1)]:
        save(
            c,
            "/outbounds/2/members",
            dict(node_ids=members, default_node_id=default),
            "PUT",
            confirm=True,
        )
        expected = "AB"[default - 1] * 2
        for _ in range(3):
            assert action(c, "/service/restart-all")["status"] == "success"
            assert p.pair(dict(port=rt.mapping[default])) == expected
            assert p.pair(entry) == expected
    gateway = rt.live[2]
    ctrl, udp = p.udp_session(entry)
    with ctrl, udp:
        assert p.datagram(udp) == "A"
        for target in "BAB":
            save(c, "/nodes/1", peers[int(target == "B")], "PUT")
            assert rt.live[2] is gateway
            assert p.pair(entry) == target * 2
            assert p.datagram(udp) == target


def test_invalid_candidate(releases, client):
    c = client
    path = "/core/install"
    save(c, path, {}, status=409)
    save(c, "/impact", dict(method="POST", path=path, body=dict(target_version="../x")), status=422)
    # Valid gzip and ELF platform fields but no executable program.
    releases[OLD].write_bytes(gzip.compress(b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00"))
    result = action(c, path)
    assert result["status"] == "failed" and "执行权限" in result["message"]
    assert not c.app.state.hub.rt.binary.exists()
    assert "执行权限" in c.get("/api/logs/download").text


def test_install_existing_stopped(releases, peers, probes, tmp_path):
    with application(tmp_path) as app, TestClient(app) as c:
        setup_network(login(c), peers)
    (tmp_path / "bin/mihomo").unlink()
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        action(c, "/service/stop")
        result = action(c, "/core/install")
        assert result["instances"] == [0]
        assert probes.probe(dict(port=7891)) == "-"
        assert probes.probe(dict(port=app.state.hub.rt.mapping[1])) == "A"
        assert wait_task(c, save(c, "/service/start", {}))["gateways"] == 2
        assert probes.probe(dict(port=7891)) == "A"
