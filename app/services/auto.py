"""One counter per running AUTO Gateway. Only confirmed choices advance the baseline."""

from dataclasses import dataclass

from ..models import Problem

INTERVAL = 5


@dataclass
class Counter:
    node: int
    processed: int | None
    failures: int = 0
    warning: str | None = None

    def consume(self, stamp, state):
        if stamp is None or (self.processed is not None and stamp <= self.processed):
            return
        self.processed = stamp
        if state == "success":
            self.failures = 0
        elif state == "failed":
            self.failures += 1

    def choose(self, pool, fallback, ready, threshold, blocked):
        current = self.node
        # REJECT has no active node. A recovered former primary can compete again.
        candidate = next(
            (k for k in pool if k != fallback and (blocked or k != current) and ready(k)), None
        )
        if blocked:
            return candidate or fallback, "入口失效" if candidate != current else "原节点恢复"
        if current == fallback:
            return candidate, "离开保底"
        if self.failures >= threshold:
            return candidate or fallback, "连续失败达阈值"
        if candidate and pool.index(candidate) < pool.index(current):
            return candidate, "高优先级回切"
        return None, None


def align(h, gw):
    if h.net.outs.get(gw.key, {}).get("type") != "AUTO":
        return
    if gw.current is not None and (gw.counter is None or gw.counter.node != gw.current):
        gw.counter = Counter(gw.current, h.checks.completed.get(gw.current))


async def decide(h, gw):
    count = gw.counter
    if gw.unknown or not count or not gw.alive:
        return
    o = h.net.outs[gw.key]
    current = count.node
    count.consume(h.checks.completed.get(current), h.results.get(current, {}).get("state"))

    def ready(k):
        return h.results.get(k, {}).get("state") == "success" and h.rt.valid(k)

    target, reason = count.choose(
        o["node_ids"],
        o["default_node_id"],
        ready,
        h.health.failure_threshold,
        gw.blocked is not None,
    )
    if target is None:
        return
    message = f"{gw.name} AUTO {reason} #{current} → #{target}"
    try:
        if not h.rt.valid(target):
            # An unavailable mandatory fallback must never leave the failed route open.
            if gw.blocked != target:
                h.events.write(
                    "switch",
                    message + " 保底入口失效，阻断转发",
                    True,
                    outbound_id=gw.key,
                    node_id=target,
                )
                await h.rt.block(gw, target)
            return
        ok = await gw.select(target)
    except Problem as exc:
        count.warning = "切换结果未知" if exc.body["code"] == "unknown" else str(exc)
        h.events.write(
            "switch", message + " " + count.warning, True, outbound_id=gw.key, node_id=target
        )
        return
    gw.blocked = None
    align(h, gw)
    gw.counter.warning = None if ok else "已切换，旧连接清理失败"
    h.events.write(
        "switch",
        message + " " + (gw.counter.warning or "已核实"),
        not ok,
        outbound_id=gw.key,
        node_id=target,
    )


async def round_once(h):
    if not any(k > 0 and gw.counter for k, gw in h.rt.live.items()):
        return
    await h.rt.observe()
    for key, gw in list(h.rt.live.items()):
        if key > 0 and gw.counter:
            await decide(h, gw)
