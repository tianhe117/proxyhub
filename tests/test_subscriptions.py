from contextlib import ExitStack
from socketserver import ThreadingTCPServer
from threading import Thread
from unittest.mock import patch

import pytest
from test_direct import bind, inbound, start
from test_manual import Marker, group, node, selection, traffic

from app import subscriptions
from app.mihomo import Problem
from app.storage import database

SOURCE = {"name": "one", "url": "https://example.invalid/"}
GOOD = "{name: Same, type: http, server: 127.0.0.1, port: 1080}"
BAD = GOOD.replace("http", "invalidkind")


def preview(c, text, key=1):
    with patch("app.subscriptions.download", return_value=text):
        return c.post(f"subscriptions/{key}/sync-preview")


def confirm(c, p):
    return c.post("previews/" + p["preview_token"] + "/confirm")


def test_sources(gateway, tmp_path):
    c = gateway
    assert (
        c.post("subscriptions", json=SOURCE | {"url": "http://localhost"}).status_code
        == 422
    )
    assert subscriptions.usage("Upload=0; download=-1; total=x;expire=0") == (
        0,
        None,
        None,
        None,
    )
    with ExitStack() as stack:
        for i, tag in enumerate((b"A", b"B", b"C"), 1):
            server = stack.enter_context(ThreadingTCPServer(("127.0.0.1", 0), Marker))
            server.tag = tag
            Thread(target=server.serve_forever, daemon=True).start()
            stack.callback(server.shutdown)
            port = server.server_address[1]
            if i == 3:
                node(c, port)
                break
            res = c.post("subscriptions", json=SOURCE | {"name": str(i)})
            assert res.status_code == 201 and "invalid" not in res.text
            valid = GOOD.replace("1080", str(port))
            p = preview(
                c,
                f"proxies: [{BAD.replace('Same', 'a')},{valid},{BAD.replace('Same', 'b')},null]\nrules: [MATCH,DIRECT]",
                i,
            ).json()
            assert [s["position"] for s in p["nodes"]["skipped"]] == [1, 3, 4]
            assert confirm(c, p).is_success
            assert confirm(c, p).status_code == 409
        assert "yaml" not in c.get("nodes/1?include_yaml=true").json()
        assert (
            c.post("deletions/preview", json={"resource": "nodes", "id": 1}).status_code
            == 422
        )
        g = group(c, [1, 2, 3])
        entry = inbound(c)
        bind(c, entry, g)
        bind(c, inbound(c), group(c, [1]))
        state = start(c)
        for i, tag in enumerate((b"A", b"B", b"C"), 1):
            assert c.put(
                "outbounds/1/selection", json=selection(state, g, i)
            ).is_success
            assert traffic([entry]) == tag
        assert c.post("subscriptions/1/sync-preview").status_code == 409
        with patch("app.subscriptions.download", return_value=(0, 1, 2, None)):
            assert c.post("subscriptions/1/refresh").json()["upload_bytes"] == 0
        c.post("runtime/stop")
    c.put("outbounds/1/selection", json=selection(c.get("status").json(), g, 1))

    def deletion():
        return c.post(
            "deletions/preview", json={"resource": "subscriptions", "id": 1}
        ).json()

    d = deletion()
    assert d["removed_route_inbound_ids"] == [2] and d["default_changes"][0]["to"] == 2
    assert c.delete("previews/" + d["preview_token"]).status_code == 204
    assert confirm(c, d).status_code == 409
    assert confirm(c, deletion()).is_success
    state = c.get("status").json()
    assert len(state["inbounds"]) == 2 and len(state["routes"]) == 1
    assert state["outbounds"][0]["node_ids"] == [2, 3]


def test_diff(gateway, tmp_path):
    c = gateway
    c.post("subscriptions", json=SOURCE)
    before = (
        f"proxies: [{GOOD},{GOOD.replace('Same', 'AB')},{GOOD.replace('Same', 'CD')}]"
    )
    assert confirm(c, preview(c, before).json()).is_success
    group(c, [2, 3, 1])
    p = preview(c, before).json()
    with patch("app.services.time", monotonic=lambda: float("inf")):
        assert confirm(c, p).status_code == 409
    with patch(
        "app.subscriptions.download",
        side_effect=Problem("下载失败", "upstream_failed", 502),
    ):
        assert c.post("subscriptions/1/refresh").status_code == 502
    p = preview(c, before).json()
    assert c.put(
        "subscriptions/1",
        json={
            "name": "edited",
            "include_terms": " samE, Ab,\n New ",
            "exclude_terms": "b",
        },
    ).is_success
    assert confirm(c, p).status_code == 409
    for text in (
        "[]",
        "proxies: []",
        f"proxies: [{BAD}]",
        f"proxies: [{GOOD},{GOOD}]",
        f"proxies: [{GOOD.replace('Same', 'AB')},{GOOD.replace('Same', 'AB')}]",
    ):
        assert preview(c, text).status_code == 422
    after = before.replace("1080", "1081").replace("CD", "New")
    p = preview(c, after).json()
    assert [r["reason"] for r in p["nodes"]["removed"]] == ["被过滤", "来源已移除"]
    assert p["nodes"]["changed"] == [{"id": 1, "name": "Same", "fields": ["port"]}]
    assert p["default_changes"] == [{"outbound_id": 1, "from": 2, "to": 1}]
    with database(tmp_path) as db:
        db.execute(
            "CREATE TRIGGER fail BEFORE INSERT ON node BEGIN SELECT RAISE(ABORT,'fail'); END"
        )
    assert confirm(c, p).status_code == 500
    state = c.get("status").json()
    assert (
        state["outbounds"][0]["node_ids"] == [2, 3, 1]
        and state["nodes"][0]["port"] == 1080
    )
    with database(tmp_path) as db:
        db.execute("DROP TRIGGER fail")
    assert confirm(c, preview(c, after).json()).is_success
    assert c.get("outbounds/1").json()["default_node_id"] == 1
    assert c.get("nodes/1").json()["port"] == 1081


def test_unattributed():
    with (
        patch(
            "app.mihomo.check",
            side_effect=[Problem("失败", "invalid_config"), None, None],
        ),
        pytest.raises(Problem, match="无法定位"),
    ):
        subscriptions.candidates(
            None,
            subscriptions.Subscription(**SOURCE),
            f"proxies: [{GOOD},{GOOD.replace('Same', 'other')}]",
        )
