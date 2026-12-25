import asyncio
import time
from types import SimpleNamespace

import pytest
import yaml
from conftest import save, wait_task
from test_manual import setup_network
from test_subscriptions import add, update

from app.models import Health, Problem
from app.services import auto
from app.services.checks import Checks


def test_timeline():
    latest = {}
    pool = list("ABCF")
    counter = auto.Counter("F", None)

    def tick(at, success="", failed=""):
        nonlocal counter
        for k in success + failed:
            latest[k] = (at, "success" if k in success else "failed")
        counter.consume(*latest.get(counter.node, (None, None)))
        target, _ = counter.choose(
            pool, "F", lambda k: latest.get(k, (None, None))[1] == "success", 3, False
        )
        if target:
            counter = auto.Counter(target, latest.get(target, (None, None))[0])
        return counter.node, counter.failures

    for t in range(0, 60, 5):
        assert tick(t, "F" if t and t % 15 == 0 else "") == ("F", 0)
    assert tick(60, "CBA") == ("A", 0)
    assert counter.processed == 60
    for t in range(65, 105, 5):
        assert tick(t, failed="A" if t % 15 == 0 else "") == ("A", (t - 60) // 15)
    assert tick(105, failed="A") == ("B", 0)
    assert tick(110, "A") == ("A", 0)
    for t in (115, 120, 125):
        tick(t, failed="ABCF")
    assert counter.node == "F"
    assert tick(130, "C") == ("C", 0)
    assert tick(135, "AB", failed="C") == ("A", 0)
    counter.consume(140, "failed")
    other = auto.Counter("A", 140)
    for c in (counter, other):
        c.consume(140, "failed")
        c.consume(145, "unknown")
        assert c.processed == 145
        c.consume(150, "failed")
    assert (counter.failures, other.failures) == (2, 1)


def test_schedule():
    net = SimpleNamespace(
        nodes=dict.fromkeys((1, 2, 3)), outs={2: dict(node_ids=[1, 2]), 3: dict(node_ids=[1])}
    )
    live = dict.fromkeys((2, 3), SimpleNamespace(current=1, alive=True))
    checks = Checks(SimpleNamespace(net=net, rt=SimpleNamespace(live=live), health=Health()))
    for at in range(301):
        assert checks.due(at) == [k for k in (1, 2, 3) if at and at % (15, 60, 300)[k - 1] == 0]
    live.clear()
    assert not checks.due(301)
    assert not checks.due(315)
    assert checks.due(360) == [2]
    assert checks.due(361) == [1]


def tick(c):
    async def run():
        h = c.app.state.hub
        async with h.lock:
            await auto.round_once(h)

    c.portal.call(run)


def settings(c, p, **kw):
    body = c.get("/api/settings").json()["health"]
    body.update(url=f"https://127.0.0.1:{p.https_port}/check", **kw)
    return save(c, "/settings/health", body, "PUT")


def check(c, *ids):
    return wait_task(c, save(c, "/checks", dict(scope="nodes", node_ids=list(ids))))


@pytest.fixture
def controlled(monkeypatch):
    monkeypatch.setattr(auto, "INTERVAL", 3600)


def test_transfer_auto(feed, controlled, client, probes, peers):
    c, p = client, probes
    setup_network(c, peers)
    add(c, feed)
    update(c)
    settings(c, p)
    h = c.app.state.hub
    control = h.rt.live[3]
    path = "/outbounds/2"
    save(c, path + "/members", dict(node_ids=[1, 4, 3], default_node_id=3), "PUT")
    before = h.rt.live[2]
    save(c, path, dict(type="AUTO"), "PATCH")
    gw = h.rt.live[2]
    assert gw != before and h.rt.live[3] == control
    a, b, x = [dict(port=7890 + i) for i in (1, 2, 3)]
    with p.tunnel(x) as other:
        check(c, 4, 1, 3)
        assert gw.current == 3
        tick(c)
        assert gw.current == 1
        with p.tunnel(a) as one, p.tunnel(b) as two:
            p.status["A"] = 503
            for i in (1, 2):
                check(c, 1)
                tick(c)
                tick(c)
                assert gw.counter.failures == i and p.ping(one) == p.ping(two) == "A"
            check(c, 1)
            tick(c)
            assert p.ping(one) == p.ping(two) == "-"
            assert gw.current == 4 and gw.counter.failures == 0
            assert [p.probe(i) for i in (a, b)] == list("BB")
        p.status["A"] = 204
        check(c, 1)
        assert gw.current == 4
        tick(c)
        assert gw.current == 1 and p.probe(a) == "A"
        save(c, path + "/move", dict(node_id=4, direction="up"))
        assert gw.current == 1
        tick(c)
        assert gw.current == 4
        save(c, path + "/selection", dict(node_id=4), "PUT")
        assert gw.current == 4
        tick(c)
        assert gw.current == 1
        p.status.update(A=503, B=503)
        check(c, 1, 3, 4)
        tick(c)
        assert c.get("/api/outbounds/2").json()["all_failed"] and gw.current == 1
        settings(c, p, failure_threshold=1)
        tick(c)
        assert gw.current == 4 and p.probe(a) == "B" and p.ping(other) == "A"
        assert h.rt.live[2] == gw
        assert settings(c, p, timeout=2)["reset_outbound_ids"] == [2]
        assert not h.results and gw.counter.processed is None
        save(c, path, dict(type="MANUAL"), "PATCH")
        assert h.rt.live[2] != gw and p.probe(a) == "B" and p.ping(other) == "A"
    assert "高优先级回切" in c.get("/api/logs/download").text


def test_disconnect_and_conversion_failure(peers, client, probes, monkeypatch):
    c, p = client, probes
    setup_network(c, peers)
    h = c.app.state.hub
    path = "/service/disconnect-all"
    save(c, path, {}, status=409)
    old = h.rt.live.copy()
    with p.tunnel(dict(port=7891)) as first, p.tunnel(dict(port=7893)) as other:
        assert p.ping(first) == p.ping(other) == "A"

        async def fail():
            return False

        monkeypatch.setattr(old[3], "clear", fail)
        result = wait_task(c, save(c, path, {}, confirm=True))
        assert result["status"] == "partial" and result["errors"][0]["outbound_id"] == 3
        assert p.ping(first) == "-" and p.ping(other) == "A" and old == h.rt.live
        assert p.probe(dict(port=7891)) == "A"

        async def refuse(*args):
            raise Problem("拒绝启动")

        with monkeypatch.context() as m:
            m.setattr(h.rt, "prepare", refuse)
            save(c, "/outbounds/2", dict(type="AUTO"), "PATCH", 422)
            assert h.net.outs[2]["type"] == "MANUAL" and h.rt.live[2] == old[2]
        monkeypatch.setattr(type(old[2]), "start", refuse)
        result = save(c, "/outbounds/2", dict(type="AUTO"), "PATCH")
        assert result["status"] == "partial" and result["saved"] and not result["listening"]
        assert result["item"]["type"] == "AUTO" and len(h.net.bindings(2)) == 2
        assert p.ping(other) == "A" and 2 not in h.rt.live


def test_scheduled_real(peers, client, probes):
    c, p = client, probes
    settings(c, p, current_interval=10, standby_interval=10)
    setup_network(c, peers)
    save(c, "/outbounds/2", dict(type="AUTO"), "PATCH")
    h = c.app.state.hub
    gw = h.rt.live[2]
    assert gw.current == 1 and not h.results
    time.sleep(8)
    assert not h.results
    end = time.monotonic() + 10
    while gw.current == 1 and time.monotonic() < end:
        time.sleep(0.1)
    assert gw.current == 2 and p.probe(dict(port=7891)) == "B"
    assert p.hits == dict(A=1, B=1)
    assert all(r["source"] == "scheduled" for r in h.results.values())
    wait_task(c, save(c, "/service/stop", {}, confirm=True))
    end = time.monotonic() + 13
    while min(p.hits.values()) < 2 and time.monotonic() < end:
        time.sleep(0.1)
    assert p.hits == dict(A=2, B=2) and set(h.rt.live) == {0}


def test_load(feed, client, probes, monkeypatch):
    c, p = client, probes
    feed.raw = yaml.safe_dump(dict(proxies=[feed.nodes[0] | dict(name=str(i)) for i in range(201)]))
    add(c, feed)
    update(c)
    h = c.app.state.hub
    assert len(h.net.nodes) == 201
    settings(c, p, max_concurrency=6)
    peak = 0
    real = h.checks.request

    async def counted(*args):
        nonlocal peak
        peak = max(peak, h.checks.running)
        return await real(*args)

    monkeypatch.setattr(h.checks, "request", counted)

    async def submit():
        async with h.lock:
            checks = h.checks
            checks.schedule.clear()
            checks.due(time.monotonic())
            for k in checks.due(time.monotonic() + 300):
                checks.pending[k] = asyncio.create_task(checks.scheduled(k))
            assert not checks.due(time.monotonic() + 600)

    c.portal.call(submit)
    assert check(c, *range(1, 11))["status"] == "success"
    end = time.monotonic() + 30
    while h.checks.pending and time.monotonic() < end:
        time.sleep(0.1)
    assert peak == 6 and p.hits["A"] == 211 and len(h.results) == 201


def test_shared_counters(peers, controlled, client, probes, monkeypatch):
    c, p = client, probes
    setup_network(c, peers)
    settings(c, p)
    h = c.app.state.hub
    save(c, "/outbounds/2", dict(type="AUTO"), "PATCH")
    g = h.rt.live[2]
    p.status["A"] = 503
    check(c, 1)
    tick(c)
    save(c, "/outbounds/3", dict(type="AUTO"), "PATCH")
    other = h.rt.live[3]
    tick(c)
    assert (g.counter.failures, other.counter.failures) == (1, 0)
    check(c, 1)
    check(c, 1)
    tick(c)
    assert (g.counter.failures, other.counter.failures) == (2, 1)
    with monkeypatch.context() as m:

        async def unknown(*args):
            raise Problem("未知")

        m.setattr(h.rt.live[0], "request", unknown)
        check(c, 1)
        tick(c)
        assert h.results[1]["state"] == "unknown"
        assert not c.get("/api/outbounds/2").json()["all_failed"]
        assert (g.counter.failures, other.counter.failures) == (2, 1)
        assert g.counter.processed == h.checks.completed[1]
    save(c, "/nodes/2", peers[0], "PUT")
    assert (g.counter.failures, other.counter.failures) == (2, 1)
    save(c, "/nodes/1", peers[1], "PUT")
    assert (g.counter.failures, other.counter.failures) == (0, 0)
    assert g.counter.processed is other.counter.processed is None
    save(c, "/outbounds/2/members", dict(node_ids=[1]), "PUT")
    with p.tunnel(dict(port=7891)) as s:
        assert p.ping(s) == "B"
        p.status["B"] = 503
        settings(c, p, failure_threshold=1)
        check(c, 1)
        tick(c)
        tick(c)
        assert p.ping(s) == "B"


def test_auto_errors(peers, controlled, client, probes, monkeypatch):
    c, p = client, probes
    setup_network(c, peers)
    settings(c, p, failure_threshold=1)
    h = c.app.state.hub
    save(c, "/outbounds/2", dict(type="AUTO"), "PATCH")
    g = h.rt.live[2]
    original = g.request
    mode = "failed"
    pending = False

    async def inject(url, method="GET", **kw):
        nonlocal pending
        if method == "PUT":
            if mode == "failed":
                raise Problem("拒绝")
            pending = True
        if method == "GET" and mode == "unknown" and pending:
            raise Problem("查询异常")
        if method == "DELETE" and mode == "cleanup":
            raise Problem("清理异常")
        return await original(url, method, **kw)

    monkeypatch.setattr(g, "request", inject)
    entry = dict(port=7891)
    with p.tunnel(entry) as s:
        assert p.ping(s) == "A"
        p.status["A"] = 503
        check(c, 1, 2)
        tick(c)
        assert g.counter.failures == 1 and p.ping(s) == "A" and g.current == 1
        mode = "unknown"
        tick(c)
        assert g.unknown and g.counter.failures == 1 and p.ping(s) == "A" and p.probe(entry) == "B"
        mode = "ok"
        tick(c)
        assert g.current == 2 and g.counter.failures == 0 and p.ping(s) == "-"
    with p.tunnel(entry) as s:
        assert p.ping(s) == "B"
        mode = "cleanup"
        p.status["B"] = 503
        check(c, 2)
        tick(c)
        assert g.current == 1 and "清理失败" in g.counter.warning
        assert p.ping(s) == "B" and p.probe(entry) == "A"


def test_block_and_resume(feed, peers, controlled, client, probes):
    c, p = client, probes
    setup_network(c, peers)
    add(c, feed)
    update(c)
    settings(c, p)
    h = c.app.state.hub
    save(c, "/outbounds/2/members", dict(node_ids=[1, 4], default_node_id=4), "PUT")
    save(c, "/outbounds/2", dict(type="AUTO"), "PATCH")
    g = h.rt.live[2]
    entry = dict(port=7891)
    check(c, 1, 4)
    tick(c)
    assert g.current == 1 and p.probe(entry) == "A"

    def terminate(key):
        c.portal.call(h.rt.live[key].proc.terminate)
        for _ in range(100):
            if key not in h.rt.live:
                return
            time.sleep(0.02)
        raise TimeoutError

    terminate(0)
    assert c.get("/api/outbounds/2").json()["state"] == "blocked" and p.probe(entry) == "-"
    tick(c)
    assert g.current == 4 and p.probe(entry) == "B" and p.probe(dict(port=7893)) == "-"
    save(c, "/nodes/2", peers[0], "PUT")
    tick(c)
    assert g.current == 1 and p.probe(entry) == "A"
    terminate(-1)
    assert p.probe(entry) == "A"
    settings(c, p, failure_threshold=1)
    p.status["A"] = 503
    check(c, 1)
    tick(c)
    assert g.blocked == 4 and p.probe(entry) == "-"
    p.status["A"] = 204
    check(c, 1)
    tick(c)
    assert g.current == 1 and p.probe(entry) == "A"
    p.status["A"] = 503
    check(c, 1)
    tick(c)
    assert g.blocked == 4 and p.probe(entry) == "-"
    feed.raw = yaml.safe_dump(dict(proxies=feed.nodes + [feed.nodes[0] | dict(name="new")]))
    update(c)
    assert h.rt.live[2] == g and g.current == 4 and p.probe(entry) == "B"


def test_auto_restart(tmp_path, peers, probes):
    from conftest import login
    from fastapi.testclient import TestClient

    from app.main import application

    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        setup_network(c, peers)
        settings(c, probes)
        wait_task(c, save(c, "/service/stop", {}, confirm=True))
        assert not save(c, "/outbounds/2", dict(type="AUTO"), "PATCH")["changed"]
        save(c, "/outbounds/2/selection", dict(node_id=2), "PUT")
        check(c, 1)
        wait_task(c, save(c, "/service/start", {}))
        h = app.state.hub
        assert h.rt.live[2].current == 2
        tick(c)
        assert h.rt.live[2].current == 1
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        h = app.state.hub
        assert h.rt.live[2].counter == auto.Counter(2, None)
        assert probes.probe(dict(port=7891)) == "B"
        assert not h.results and h.net.outs[2]["type"] == "AUTO"


def test_health_boundaries(client):
    for value in [1, 10]:
        settings = Health(
            timeout=1 if value == 1 else 30,
            current_interval=10 if value == 1 else 3600,
            standby_interval=10 if value == 1 else 3600,
            ungrouped_interval=10 if value == 1 else 3600,
            failure_threshold=value,
            expected_status=100 if value == 1 else 599,
            max_concurrency=value,
        )
        assert (
            save(client, "/settings/health", settings.model_dump(), "PUT")["health"]
            == settings.model_dump()
        )
    for field in Health.model_fields:
        body = settings.model_dump()
        del body[field]
        save(client, "/settings/health", body, "PUT", 422)
    assert client.get("/api/settings").json()["health"] == settings.model_dump()
