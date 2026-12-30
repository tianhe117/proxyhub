import contextlib
import secrets
import socketserver
import sqlite3
import time
from pathlib import Path

import pytest
import yaml
from conftest import login, save, wait_task
from fastapi.testclient import TestClient

from app.auth import hasher
from app.database import Network
from app.main import application
from app.models import Problem
from app.runtime.mihomo import Instance, InvalidProxy
from app.services import subscriptions

SUB = "/subscriptions"
ONE = SUB + "/1"


def add(c, feed, name="S", **kw):
    return save(c, SUB, dict(name=name, url=feed.url, **kw))


def update(c, key=1, op="sync", ok=True):
    result = wait_task(c, save(c, f"{SUB}/{key}/{op}", status=202))
    c.headers["If-Match"] = c.get("/api/session").headers["etag"]
    assert result["status"] == ("success" if ok else "failed"), result.get("message")
    return result


def pool(c, ids, default=None):
    key = save(c, "/outbounds", dict(name="M", node_ids=ids, default_node_id=default))["id"]
    iid = save(c, "/inbounds", dict(name="I", port=7790 + key, options={"udp": True}))["id"]
    save(c, f"/routes/{iid}", dict(outbound_id=key), "PUT")
    return dict(port=7790 + key)


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_migration(tmp_path, version):
    with contextlib.closing(sqlite3.connect(tmp_path / "proxyhub.db")) as db, db:
        db.executescript(Path("app/schema.sql").read_text())
        db.execute(
            "INSERT INTO admin VALUES(1,?,?)", ("original", hasher.hash(secrets.token_hex()))
        )
        db.execute("INSERT INTO nodes VALUES(4,'A','socks5','{}')")
        db.execute("INSERT INTO outbounds VALUES(5,'M','MANUAL',4)")
        db.execute("INSERT INTO outbound_members VALUES(5,4,0)")
        db.execute("INSERT INTO inbounds VALUES(2,'I','mixed',7890,'{}',5)")
        db.execute("INSERT INTO outbounds VALUES(8,'old','MANUAL',NULL)")
        db.execute("DELETE FROM outbounds WHERE id=8")
        if version >= 2:
            db.executescript(Path("app/subscriptions.sql").read_text())
        if version >= 3:
            db.executescript(Path("app/auto.sql").read_text())
            db.execute(
                "INSERT INTO subscriptions(name,url,include,exclude,environment,total) "
                "VALUES('S','https://example.org','','','{}',123)"
            )
        if version == 4:
            db.execute("ALTER TABLE subscriptions ADD COLUMN reset_cycle_months INTEGER")
            db.execute("PRAGMA user_version=4")
    for _ in range(2):
        with application(tmp_path) as app:
            h = app.state.hub
            assert h.db.execute("PRAGMA user_version").fetchone()[0] == 5
            assert h.db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert h.net.next_id(h.db, "outbounds") == 9
            assert h.username == "original"
            if version >= 3:
                assert h.net.subscriptions[1]["reset_cycle_months"] is None
                assert h.net.subscriptions[1]["total"] == 123
                assert h.net.subscriptions[1]["note"] == ""
            else:
                assert not h.net.subscriptions
            assert h.net.nodes[4]["subscription_id"] is None and h.net.outs[5]["node_ids"] == [4]
            assert (
                h.net.bindings(5)[0]["id"] == 2
                and not h.db.execute("PRAGMA foreign_key_check").fetchall()
            )


def test_subscription_note(tmp_path):
    note = "private-marker\n".ljust(500, "字")
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        body = dict(name="S", url="https://example.org")
        save(c, SUB, dict(body, note=note), status=422)
        assert "note" not in save(c, SUB, body)["item"]
        assert c.get("/api" + ONE).json()["note"] == ""
        assert "note" not in save(c, ONE, dict(note=note), "PATCH")["item"]
        for bad in (None, True, 42, note + "字"):
            save(c, ONE, dict(note=bad), "PATCH", status=422)
        save(c, ONE, dict(name="edited"), "PATCH")
        assert "note" not in c.get("/api" + SUB).json()["items"][0]
        assert "note" not in c.get("/api/dashboard").json()["subscriptions"][0]
        logs = c.get("/api/logs/download")
        assert logs.is_success and "private-marker" not in logs.text
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        assert c.get("/api" + ONE).json()["note"] == note
        save(c, ONE, dict(note=""), "PATCH")
        assert c.get("/api" + ONE).json()["note"] == ""


def test_reset_cycle(tmp_path):
    field = "reset_cycle_months"
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        body = dict(name="S", url="https://example.org")
        assert save(c, SUB, body)["item"][field] is None
        for bad in (True, False, "1", 1.0, 0, 2, 13):
            save(c, SUB, body | {field: bad}, status=422)
            save(c, ONE, {field: bad}, "PATCH", status=422)
        for months in (1, 3, 6, 12):
            assert save(c, ONE, {field: months}, "PATCH")["item"][field] == months
            assert c.get("/api/subscriptions").json()["items"][0][field] == months
            assert c.get("/api/dashboard").json()["subscriptions"][0][field] == months
        save(c, ONE, dict(name="edited"), "PATCH")
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        assert c.get("/api/subscriptions/1").json()[field] == 12
        assert save(c, ONE, {field: None}, "PATCH")["item"][field] is None


def test_no_core_subscriptions(client):
    c = client
    for url in ["http://localhost", "", "https://x@localhost", "https://a:65536"]:
        save(c, SUB, dict(name="S", url=url), status=422)
    save(c, SUB, dict(name="S", url="https://localhost"))
    save(c, ONE + "/sync", status=503)
    assert len(c.get("/api/nodes").json()["items"]) == 2
    save(c, ONE, method="DELETE")


def test_fetch(feed, tmp_path, monkeypatch):
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        h = app.state.hub
        add(c, feed, reset_cycle_months=3)
        assert not feed.agents
        save(c, ONE, dict(url="", name="new", note="keep"), "PATCH")
        feed.hold = True
        r = update(c, op="refresh")
        assert c.get("/api" + ONE).json()["note"] == "keep"
        assert r["upload"] == 1 and r["total"] == 4096 and not h.net.nodes
        feed.resume.set()
        feed.hold = False
        assert feed.agents == ["mihomo/1.19.36"]
        save(c, ONE, dict(url=feed.base + "/redirect"), "PATCH")
        r = update(c)
        assert c.get("/api" + ONE).json()["note"] == "keep"
        assert h.net.subscriptions[1]["reset_cycle_months"] == 3
        assert r["added"] == 2
        pid = h.rt.live[-1].proc.pid
        raw = h.net.subscriptions[1]["raw"]
        feed.code = 206
        feed.raw = yaml.safe_dump(dict(proxies=[feed.nodes[0]]))
        assert "部分内容" in update(c, ok=False)["message"]
        assert h.net.subscriptions[1]["raw"] == raw and len(h.net.nodes) == 2
        feed.code = 200
        feed.info = "total=-1; expire=broken; upload=34"
        feed.raw = "invalid"
        wait_task(c, save(c, "/service/stop", {}, confirm=True))
        r = update(c, op="refresh")
        assert r["total"] is None and r["expire"] is None and r["download"] is None
        assert h.rt.live[-1].proc.pid == pid and h.net.subscriptions[1]["raw"] == raw
        feed.redirect = "http://127.0.0.1"
        for op in ("sync", "refresh"):
            assert update(c, op=op, ok=False)["preserved"]
        assert h.net.subscriptions[1]["refreshed_at"] == r["refreshed_at"]
        assert h.net.subscriptions[1]["upload"] == 34
        save(c, ONE, dict(url=feed.url.replace("127.0.0.1", "localhost")), "PATCH")
        assert "证书" in update(c, op="refresh", ok=False)["message"]
        save(c, ONE, dict(url=feed.url, include="not-yet"), "PATCH")
        monkeypatch.delenv("SSL_CERT_FILE")
        assert "证书" in update(c, ok=False)["message"]
        for path in ["subscriptions", "subscriptions/1", "dashboard", "logs/download"]:
            assert feed.token not in c.get("/api/" + path).text
        calls = len(feed.agents)
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        h = app.state.hub
        assert len(feed.agents) == calls and len(h.net.nodes) == 2 and -1 in h.rt.live
        assert h.net.subscriptions[1]["raw"] == raw
        assert c.get("/api/dashboard").json()["stats"]["subscriptions"]["failed"] == 1


def test_filters_and_read_only(feed, client):
    c = client
    add(c, feed, include=" ,[a],\n , b. ", exclude="skip")
    one = feed.nodes[0]
    names = [" [A]", "[a]", "[A]", "[A] ", "B.", "Bx", "B.skip", "SKIP[A]"]
    feed.raw = yaml.safe_dump(dict(proxies=[dict(one, name=n) for n in names]))
    assert update(c)["added"] == 5
    h = c.app.state.hub
    assert {x["name"] for x in h.net.nodes.values()} == set(names[:5])
    assert c.get("/api/nodes/1/yaml").status_code == 409
    save(c, "/nodes/1", dict(yaml=yaml.safe_dump(one)), "PUT", 409)
    save(c, "/nodes/1", method="DELETE", status=409)
    pid = h.rt.live[-1].proc.pid
    for bad in [
        "---\n{}\n---\n{}",
        "{}",
        "proxies: {}",
        "proxies: []",
        "proxies: []\nproxies: []",
        yaml.safe_dump(dict(proxies=[dict(one, name="[A]"), one, dict(one)])),
        yaml.safe_dump(
            dict(
                proxies=[dict(one, name="[A]")],
                dns={"nameserver-policy": {"geosite:test": ["127.0.0.1"]}},
            )
        ),
        yaml.safe_dump(
            dict(proxies=[dict(one, name="[A]")], dns={"nameserver": ["https://localhost#group"]})
        ),
        yaml.safe_dump(dict(proxies=[dict(one, name="[A]", type="bad-kind")])),
    ]:
        feed.raw = bad
        assert update(c, ok=False)["preserved"]
        assert h.rt.live[-1].proc.pid == pid and len(h.net.nodes) == 5
    save(c, ONE, dict(include="", exclude=""), "PATCH")
    secret = secrets.token_hex()
    feed.raw = yaml.safe_dump(
        dict(
            proxies=[
                one,
                dict(one, name="bad", type="missing", password=secret),
                dict(one, name="file", **{"dialer-proxy": "x"}),
                dict(one, name="err", type="also-missing"),
                None,
            ]
        )
    )
    r = update(c)
    assert [i["position"] for i in r["skipped_items"]] == [2, 3, 4, 5]
    assert secret not in str(r) + c.get("/api/logs/download").text


def test_sync_cleanup(feed, client, probes):
    c, p = client, probes
    h = c.app.state.hub
    add(c, feed)
    update(c)
    port = h.rt.mapping[1]
    a, b = feed.nodes
    first = pool(c, [1, 2], 2)
    second = pool(c, [2])
    third = pool(c, [1])
    control = h.rt.live[4]
    assert p.probe(first) == "B" and p.probe(third) == "A"
    refs = save(c, ONE, method="DELETE", status=409)["references"]
    assert [o["id"] for o in refs] == [2, 3, 4]
    with p.tunnel(third) as past:
        assert p.ping(past) == "A"
        feed.raw = yaml.safe_dump(
            dict(proxies=[dict(b, name="A"), dict(a, name="D"), dict(b, type="invalid")])
        )
        r = update(c)
        assert [r[k] for k in ("added", "removed", "updated", "skipped")] == [1, 1, 1, 1]
        assert r["empty_outbound_ids"] == [3] and r["changed"] == [-1, 2, 3]
        assert h.rt.live[4] is control and p.ping(past) == "-"
    assert set(h.net.nodes) == {1, 3} and h.rt.mapping[1] == port
    assert h.net.outs[2]["node_ids"] == [1] and h.net.outs[2]["default_node_id"] == 1
    assert h.net.outs[3]["default_node_id"] is None and h.net.bindings(3)
    assert [p.probe(i) for i in [first, second, third]] == list("B-B")
    assert Network(h.db).outs == h.net.outs and Network(h.db).subscriptions[1]["raw"] == feed.raw
    assert not update(c)["changed"]
    wait_task(c, save(c, "/service/stop", {}, confirm=True))
    save(c, ONE, method="DELETE", status=409)
    for oid in (2, 4):
        save(c, f"/outbounds/{oid}/members", dict(node_ids=[]), "PUT")
    save(c, ONE, method="DELETE")
    assert not h.rt.live and not h.rt.mapping and not Network(h.db).subscriptions


def test_dns_and_shared_nodes(feed, client, probes, peers):
    c, p = client, probes
    h = c.app.state.hub
    save(c, "/nodes", peers[0])
    port = p.port()
    resolvers = []
    docs = []
    with contextlib.ExitStack() as stack:
        for sid, host in enumerate(["127.0.0.2", "127.0.0.3"], 1):
            peer = stack.enter_context(p.Server((host, port), p.Peer))
            peer.node = "AB"[sid - 1]
            p.serve(peer)
            stack.callback(peer.shutdown)
            dns = stack.enter_context(socketserver.UDPServer((p.HOST, 0), p.Resolver))
            dns.queries = 0
            dns.address = host
            resolvers.append(dns)
            ns = [f"{p.HOST}:{p.serve(dns)}"]
            stack.callback(dns.shutdown)
            policy = (
                {"nameserver-policy": {"+.test": ns}}
                if sid == 1
                else {"proxy-server-nameserver": ns}
            )
            doc = {
                "dns": dict(
                    enable=True, listen="0.0.0.0:5460", nameserver=["127.0.0.1:1"], **policy
                ),
                "proxies": [p.node("A", port, "node.test")],
                "mixed-port": 8765,
                "tun": {"enable": True},
                "external-controller": "0.0.0.0:9801",
                "rules": ["MATCH,DIRECT"],
                "script": "invalid",
                "proxy-providers": {"bad": {"type": "http", "url": feed.url}},
            }
            docs.append(doc)
            feed.raw = yaml.safe_dump(doc)
            add(c, feed, str(sid))
            update(c, sid)
            config = h.rt.live[-sid].config
            assert "listen" not in config["dns"] and config["rules"] == ["MATCH,REJECT"]
            assert set(config).isdisjoint({"tun", "mixed-port", "script", "proxy-providers"})
        assert (
            len({i.folder for i in h.rt.live.values()})
            == len({i.secret for i in h.rt.live.values()})
            == 3
        )
        assert [p.pair(dict(port=h.rt.mapping[k])) for k in [1, 2, 3]] == ["AA", "AA", "BB"]
        assert all(s.queries for s in resolvers)
        a = pool(c, [2, 3, 1])
        b = pool(c, [2, 3], 3)
        assert p.pair(a) == "AA" and p.pair(b) == "BB"
        for k, tag in [(3, "B"), (1, "A"), (2, "A")]:
            save(c, "/outbounds/2/selection", dict(node_id=k), "PUT", confirm=True)
            assert p.probe(a) == tag
        settings = c.get("/api/settings").json()["health"]
        save(
            c, "/settings/health", settings | dict(url=f"https://127.0.0.1:{p.https_port}/"), "PUT"
        )
        for sid in ["self", 1, 2]:
            assert (
                wait_task(c, save(c, "/checks", dict(scope="source", source_id=sid)))["total"] == 1
            )
        assert p.hits == {"A": 2, "B": 1}
        keep = h.rt.live.copy()
        with p.tunnel(a) as old, p.tunnel(b) as control:
            assert p.ping(old) == "A" and p.ping(control) == "B"
            feed.raw = yaml.safe_dump(docs[0] | {"dns": docs[1]["dns"]})
            assert update(c)["changed"] == [-1]
            assert p.ping(old) == "-" and p.ping(control) == "B"
            assert set(h.results) == {1, 3} and p.probe(a) == "B"
            assert all(h.rt.live[k] is keep[k] for k in [0, -2, 2, 3])
            h.rt.live[-1].proc.terminate()
            for _ in range(100):
                if c.get("/api/routes").json()["items"][0]["exit"]["state"] == "blocked":
                    break
                time.sleep(0.02)
            assert p.probe(a) == "-" and p.ping(control) == "B"
            assert c.get("/api/subscriptions/1").json()["provider"] == "failed"
            feed.raw = yaml.safe_dump(docs[0])
            update(c)
            assert p.probe(a) == "A" and p.ping(control) == "B"


@pytest.mark.parametrize("failure", ["unknown", "inconsistent", "launch", "commit"])
def test_rollback_subscription(feed, tmp_path, probes, monkeypatch, failure):
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        h = app.state.hub
        add(c, feed)
        update(c)
        front = pool(c, [1, 2], 2)
        assert probes.probe(front) == "B"
        before = h.net.subscriptions[1].copy()
        mappings = h.rt.mapping.copy()
        initial = h.rt.live.copy()
        feed.raw = yaml.safe_dump(dict(proxies=[feed.nodes[0], dict(feed.nodes[1], name="C")]))

        async def bad_preflight(rt, env, items):
            if failure == "unknown":
                raise Problem("无法定位")
            if len(items) > 1:
                raise InvalidProxy(0)

        start = Instance.start

        async def fail_start(self):
            if self.key == 2 and not hasattr(fail_start, "once"):
                fail_start.once = True
                raise Problem("模拟启动失败")
            await start(self)

        if failure in ["unknown", "inconsistent"]:
            monkeypatch.setattr(subscriptions, "preflight", bad_preflight)
        elif failure == "launch":
            monkeypatch.setattr(Instance, "start", fail_start)
        else:
            h.db.execute(
                "CREATE TEMP TRIGGER reject BEFORE DELETE ON nodes BEGIN SELECT RAISE(ABORT,'fail'); END"
            )
        r = update(c, ok=False)
        if failure in ["unknown", "inconsistent"]:
            assert h.rt.live == initial and r["stage"] == "校验"
        else:
            assert r["unrecovered"] == [] and r["stage"] == (
                "保存" if failure == "commit" else "应用"
            )
        assert probes.probe(front) == "B" and mappings == h.rt.mapping
        assert h.net.subscriptions[1] == before | dict(sync_error=r["message"])
        assert all((i.folder / "process.json").is_file() for i in h.rt.live.values())
    with application(tmp_path) as app, TestClient(app) as c:
        login(c)
        h = app.state.hub
        assert probes.probe(front) == "B" and h.net.outs[2]["node_ids"] == [1, 2]
        assert h.net.subscriptions[1]["raw"] == before["raw"]


def test_not_overwritten(feed, client):
    c = client
    add(c, feed)
    feed.hold = True
    job = save(c, ONE + "/sync")
    assert feed.waiting.wait(3)
    save(c, ONE + "/refresh", status=409)
    save(c, ONE, dict(include="new"), "PATCH")
    feed.resume.set()
    assert wait_task(c, job)["status"] == "failed"
    assert c.get("/api/subscriptions/1").json()["include"] == "new"
    assert not c.app.state.hub.net.nodes


def test_filtered_update_and_stale_check(feed, client, probes):
    c, p = client, probes
    h = c.app.state.hub
    add(c, feed)
    update(c)
    settings = c.get("/api/settings").json()["health"]
    save(c, "/settings/health", settings | dict(url=f"https://127.0.0.1:{p.https_port}/"), "PUT")
    wait_task(c, save(c, "/checks", dict(scope="all")))
    assert set(h.results) == {1, 2}
    p.delay["A"] = 1.5
    job = save(c, "/checks", dict(scope="nodes", node_ids=[1]))
    for _ in range(100):
        if p.hits["A"] >= 2:
            break
        time.sleep(0.01)
    assert p.hits["A"] == 2
    before = h.rt.live[-1]
    feed.raw = yaml.safe_dump(dict(proxies=[dict(feed.nodes[1], name="A"), feed.nodes[1]]))
    assert update(c)["updated"] == 1 and before is not h.rt.live[-1]
    assert wait_task(c, job)["status"] == "partial"
    assert set(h.results) == {2}
    save(c, ONE, dict(exclude=" A "), "PATCH")
    assert len(h.net.nodes) == 2
    wait_task(c, save(c, "/service/stop", {}, confirm=True))
    assert update(c)["removed"] == 1
    assert set(h.net.nodes) == {2} and set(h.rt.live) == {-1}


def test_aliases_and_limits():
    cfg = dict(include="", exclude="")
    env, items = subscriptions.parse(
        "common: &common {type: socks5, server: localhost, port: 1234}\n"
        "proxies: [{<<: *common, name: A}, {<<: *common, name: B}]\n"
        "hosts: {node.test: 127.0.0.3}\nipv6: false",
        cfg,
    )
    assert items[0][1]["port"] == items[1][1]["port"] == 1234
    assert env == {"hosts": {"node.test": "127.0.0.3"}, "ipv6": False}
    with pytest.raises(Problem):
        subscriptions.parse("proxies: &cycle [*cycle]", cfg)
    assert subscriptions.metadata(
        "expire=0; upload=-1; total=18446744073709551615; download=0"
    ) == dict(expire=None, upload=None, download=0, total=None)


def test_two_downloads_and_deleted_source(feed, client, monkeypatch):
    import asyncio
    from threading import Event

    c = client
    add(c, feed)
    add(c, feed, "second")
    both = Event()
    resume = Event()
    entered = []

    async def fetch(*args):
        entered.append(True)
        if len(entered) == 2:
            both.set()
        await asyncio.to_thread(resume.wait, 4)
        return subscriptions.metadata(feed.info), feed.raw

    monkeypatch.setattr(subscriptions, "fetch", fetch)
    jobs = [save(c, f"{SUB}/{sid}/sync") for sid in (1, 2)]
    assert both.wait(3)
    save(c, ONE, method="DELETE")
    resume.set()
    assert wait_task(c, jobs[0])["code"] == "stale_revision"
    assert wait_task(c, jobs[1])["added"] == 2
    h = c.app.state.hub
    assert list(h.net.subscriptions) == [2] and list(h.rt.live) == [-2]
    assert set(h.net.source_nodes(2)) == {1, 2}


def test_refresh_all(client, monkeypatch):
    import asyncio
    from threading import Event

    c = client
    h = c.app.state.hub
    path = SUB + "/refresh-all"

    def start():
        return save(c, path, status=202)

    assert wait_task(c, start())["status"] == "success"
    for i in range(1, 7):
        save(c, SUB, dict(name=f"S{i}", url=f"https://example.org/{i}"))

    started, resume = Event(), Event()
    calls = []
    failures = set()

    async def fetch(url, sync, version):
        assert not sync
        sid = int(url.rsplit("/", 1)[1])
        calls.append(sid)
        if len(calls) == 3:
            started.set()
        async with asyncio.timeout(5):
            while not resume.is_set():
                await asyncio.sleep(0.01)
        if sid in failures:
            raise Problem("订阅请求超时")
        return subscriptions.metadata("upload=1; download=2; total=10"), None

    monkeypatch.setattr(subscriptions, "fetch", fetch)
    h.fetching.add(6)
    job = start()
    assert started.wait(3)
    try:
        assert save(c, path, status=409)["code"] == "busy"
        save(c, ONE + "/refresh", status=409)
        progress = c.get("/api/tasks/" + job["task_id"]).json()
        assert progress["completed"] == 1 and progress["total"] == 6
        assert len(calls) == 3
        save(c, ONE, dict(name="edited"), "PATCH")
        save(c, SUB + "/5", method="DELETE")
        failures.add(2)
    finally:
        resume.set()
    result = wait_task(c, job)
    assert result["status"] == "partial"
    assert (result["succeeded"], result["failed"], result["skipped"]) == (2, 3, 1)
    assert h.fetching == {6} and set(calls) == {1, 2, 3, 4}
    assert h.net.subscriptions[1]["refreshed_at"] is None
    assert not h.net.subscriptions[1]["refresh_error"]
    task = c.get("/api/tasks/" + job["task_id"])
    assert len(task.json()["items"]) == 6 and "example.org" not in task.text
    h.fetching.clear()
    failures.clear()
    assert wait_task(c, start())["succeeded"] == 5
    before = h.net.subscriptions[1].copy()
    failures.update(h.net.subscriptions)
    assert wait_task(c, start())["status"] == "failed"
    after = h.net.subscriptions[1]
    assert after["refresh_error"] and not after["sync_error"]
    assert after == before | {"refresh_error": after["refresh_error"]}
    assert not h.fetching and not h.net.nodes
    h.fetching.update(h.net.subscriptions)
    assert wait_task(c, start())["skipped"] == 5
    h.fetching.clear()


def test_refresh_all_preserves_connections(feed, client, probes):
    c = client
    h = c.app.state.hub
    add(c, feed)
    update(c)
    front = pool(c, [1])
    feed.info = "upload=1; download=2; total=100"
    feed.raw = "not a node list"
    live = h.rt.live.copy()
    with probes.tunnel(front) as stream:
        assert probes.ping(stream) == "A"
        assert wait_task(c, save(c, SUB + "/refresh-all", status=202))["succeeded"] == 1
        assert h.net.subscriptions[1]["total"] == 100
        assert h.rt.live == live and probes.ping(stream) == "A"
    c.headers["If-Match"] = c.get("/api/session").headers["etag"]
    wait_task(c, save(c, "/service/stop", {}, confirm=True))
    assert wait_task(c, save(c, SUB + "/refresh-all", status=202))["succeeded"] == 1
    assert not h.rt.enabled and h.rt.live == {-1: live[-1]}
