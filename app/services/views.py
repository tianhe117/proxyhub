from ..runtime.ports import ANY


def ref(item):
    return dict(id=item["id"], name=item["name"])


def snapshot(h):
    net, rt = h.net, h.rt
    outputs = {}
    for key, o in net.outs.items():
        inst = rt.live.get(key)
        running = bool(inst and inst.alive)
        if not rt.enabled:
            state = "stopped"
        elif not net.bindings(key):
            state = "unbound"
        elif not running:
            state = "failed"
        elif inst.unknown:
            state = "unknown"
        else:
            state = "direct"
        outputs[key] = {
            **o,
            "inbounds": [ref(i) for i in net.bindings(key)],
            "running": running,
            "state": state,
            "current_node_id": None,
            "members": [],
            "reason": rt.errors.get(key)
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
        routes.append(
            dict(
                inbound=item,
                listening=listening,
                outbound={k: out[k] for k in ("id", "name", "type", "default_node_id")}
                if out
                else None,
                exit=dict(state=out["state"] if out else "unbound", current_node_id=None),
                health=None,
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
        revision=h.revision,
        service_enabled=rt.enabled,
        service_state=state,
        core=h.core,
        providers=dict(running=0, total=0),
        gateways=dict(running=running, total=sum(bool(o["inbounds"]) for o in outputs.values())),
        stats=dict(
            inbounds=dict(total=len(inputs), listening=count),
            outbounds=dict(total=len(outputs), running=running),
            nodes=dict(total=0, healthy=0),
            subscriptions=dict(total=0, failed=0),
        ),
        routes=routes,
        errors=list(rt.errors.values()),
        inbounds=inputs,
        outbounds=list(outputs.values()),
    )
