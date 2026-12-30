import json
from datetime import UTC, datetime
from urllib.parse import urlsplit

from ..runtime.ports import ANY
from .auto import INTERVAL


def ref(item):
    return dict(id=item["id"], name=item["name"])


def subscription_view(h, item):
    sid = item["id"]
    count = len(h.net.source_nodes(sid))
    inst = h.rt.live.get(-sid)
    expiry = item["expire"]
    state = "unknown"
    if expiry:
        seconds = (datetime.fromisoformat(expiry) - datetime.now(UTC)).total_seconds()
        state = "expired" if seconds <= 0 else "soon" if seconds <= 5 * 86400 else "valid"
    public = {
        k: item[k]
        for k in (
            "id",
            "name",
            "include",
            "exclude",
            "reset_cycle_months",
            "upload",
            "download",
            "total",
            "expire",
            "refreshed_at",
            "synced_at",
            "refresh_error",
            "sync_error",
        )
    }
    return dict(
        **public,
        domain=urlsplit(item["url"]).hostname,
        node_count=count,
        expiry_state=state,
        summary=json.loads(item["summary"]) if item["summary"] else None,
        provider="inactive"
        if not count
        else "running"
        if inst and inst.alive and -sid not in h.rt.errors
        else "failed",
        busy=sid in h.fetching,
    )


def node_views(h):
    nodes = {}
    for key, item in h.net.nodes.items():
        params = item["params"]
        nodes[key] = dict(
            **ref(item),
            source_id=item.get("subscription_id") or "self",
            source_name=h.net.subscriptions[item["subscription_id"]]["name"]
            if item.get("subscription_id")
            else "自建",
            protocol=item["protocol"],
            server=params["server"],
            port=params.get("port"),
            port_range=params.get("ports"),
            ready=h.rt.valid(key),
            health=h.results.get(
                key, dict(state="unknown", time=None, source=None, latency_ms=None, reason=None)
            ),
            outbounds=[ref(o) for o in h.net.outs.values() if key in o["node_ids"]],
        )
    return nodes


def snapshot(h):
    net, rt = h.net, h.rt
    nodes = node_views(h)
    outputs = {}
    for key, o in net.outs.items():
        inst = rt.live.get(key)
        running = bool(inst and inst.alive)
        if not rt.enabled:
            state = "stopped"
        elif o["type"] != "DIRECT" and not o["node_ids"]:
            state = "empty"
        elif not net.bindings(key):
            state = "unbound"
        elif not running:
            state = "failed"
        elif inst.blocked is not None:
            state = "blocked"
        elif inst.unknown:
            state = "unknown"
        elif o["type"] == "DIRECT":
            state = "direct"
        else:
            state = "selected" if inst.current in o["node_ids"] else "unknown"
        counter = inst.counter if running else None
        outputs[key] = {
            "failure_count": counter.failures if counter else 0,
            "failure_threshold": h.health.failure_threshold,
            "switch_warning": counter.warning if counter else None,
            **o,
            "inbounds": [ref(i) for i in net.bindings(key)],
            "running": running,
            "state": state,
            "current_node_id": inst.current if state == "selected" else None,
            "members": [nodes[k] for k in o["node_ids"]],
            "all_failed": bool(o["node_ids"])
            and all(nodes[k]["health"]["state"] == "failed" for k in o["node_ids"]),
            "reason": (
                "Provider 入口不可用，转发阻断" if state == "blocked" else rt.errors.get(key)
            )
            or ("未安装内核" if state == "failed" and not h.core["installed"] else None),
        }
    inputs = []
    routes = []
    for i in net.ins.values():
        key = i["outbound_id"]
        out = outputs.get(key)
        inst = rt.live.get(key)
        opts = i["options"]
        auth = (
            "uuid"
            if "uuid" in opts
            else "password"
            if "password" in opts and "username" not in opts
            else "user"
            if "username" in opts
            else "none"
        )
        listening = bool(
            inst
            and inst.alive
            and all(
                (ANY, i["port"], proto) in inst.sockets
                for proto in (["tcp", "udp"] if opts.get("udp") else ["tcp"])
            )
        )
        item = {
            **i,
            "auth": auth,
            "options": {k: v for k, v in opts.items() if k not in ("uuid", "username", "password")},
            "listening": listening,
            "outbound": ref(out) if out else None,
        }
        inputs.append(item)
        current = nodes.get(out["current_node_id"]) if out else None
        result = dict(
            state=out["state"] if out else "unbound",
            current_node_id=current["id"] if current else None,
        )
        if current:
            result.update(
                name=current["name"],
                source_id=current["source_id"],
                source_name=current["source_name"],
            )
        routes.append(
            dict(
                inbound=item,
                listening=listening,
                outbound={k: out[k] for k in ("id", "name", "type", "default_node_id")}
                if out
                else None,
                exit=result,
                health=current["health"] if current else None,
                reason=out["reason"] if out else None,
            )
        )
    count = sum(i["listening"] for i in inputs)
    running = sum(o["running"] for o in outputs.values())
    state = (
        "stopped"
        if not rt.enabled
        else "no_core"
        if not h.core["installed"]
        else "partial"
        if rt.errors
        else "running"
        if count
        else "idle"
    )
    return dict(
        auto_interval=INTERVAL,
        revision=h.revision,
        service_enabled=rt.enabled,
        service_state=state,
        core=h.core,
        providers=dict(
            running=sum(k <= 0 and i.alive for k, i in rt.live.items()),
            total=len({n["source_id"] for n in nodes.values()}),
        ),
        gateways=dict(running=running, total=sum(bool(o["inbounds"]) for o in outputs.values())),
        stats=dict(
            inbounds=dict(total=len(inputs), listening=count),
            outbounds=dict(total=len(outputs), running=running),
            nodes=dict(
                total=len(nodes),
                healthy=sum(n["health"]["state"] == "success" for n in nodes.values()),
            ),
            subscriptions=dict(
                total=len(net.subscriptions),
                failed=sum(bool(s["sync_error"]) for s in net.subscriptions.values()),
            ),
        ),
        subscriptions=[subscription_view(h, s) for s in net.subscriptions.values()],
        routes=routes,
        nodes=list(nodes.values()),
        errors=list(rt.errors.values()),
        inbounds=inputs,
        outbounds=list(outputs.values()),
    )
