// The demo backend is entirely local. Never store subscription URLs or raw credentials.
import { seed, catalog, inboundHost } from "./mock/data.js"
export { defaults, scenes, protocols } from "./mock/data.js"
const key = "proxyhub.demo.v1"
function loadDemo(raw) {
  const data = JSON.parse(raw) || seed()
  for (const entry of data.ins) entry.host = inboundHost
  return data
}
export let db = loadDemo(localStorage.getItem(key))
export const node = (id) => db.nodes.find((n) => n.id === id)
export const out = (id) => db.outs.find((o) => o.id === id)
export const sub = (id) => db.subs.find((s) => s.id === id)
export const members = (id) => db.nodes.filter((n) => n.source === id)
export const bindings = (id) => db.ins.filter((i) => i.out === id)
export const refs = (id) => db.outs.filter((o) => o.pool.includes(id))
export const label = (x) => x.name + " #" + x.id
export const source = (n) => sub(n.source)?.name || "自建"
export const ready = (n) => !!(db.version && n && !sub(n.source)?.offline)
export const direct = (o) => o.type === "DIRECT"
export const running = (o) =>
  !!(o && db.service && db.version && !o.down && bindings(o.id).length && (direct(o) || o.current))
export const blocked = (o) => running(o) && !direct(o) && (!ready(node(o.current)) || o.blocked)
export const state = (o) =>
  !o
    ? "未绑定"
    : !bindings(o.id).length
      ? "无入站"
      : !direct(o) && !o.pool.length
        ? "空池"
        : !db.service
          ? "已停止"
          : !db.version
            ? "缺少内核"
            : !running(o)
              ? "启动失败"
              : o.unknown
                ? "未知"
                : blocked(o)
                  ? "转发阻断"
                  : "运行中"
export const endpoint = (o) =>
  !running(o) ? "—" : o.unknown ? "未知" : direct(o) ? "直连" : node(o.current)?.name || "—"
export const failed = (o) => o.pool.length > 0 && o.pool.every((id) => node(id).status === "失败")
export function check(ok, msg) {
  if (!ok) throw new Error(msg)
}
export function log(kind, msg, tone = "") {
  db.logs.unshift({ kind, msg, tone, time: Date.now() })
  db.logs.length = Math.min(500, db.logs.length)
}
export function persist() {
  localStorage.setItem(key, JSON.stringify(db))
}
function select(o, id) {
  o.current = id
  o.count = 0
  o.seen = node(id)?.time || 0
  o.blocked = false
}
function start(o) {
  const can = db.service && db.version && bindings(o.id).length && !o.down
  select(o, can && ready(node(o.def)) ? o.def : 0)
}
function boot() {
  db.outs.forEach(start)
  auto()
  persist()
}
export function reset(scene) {
  db = seed(scene)
  queue.clear()
  busy.clear()
  sessionStorage.removeItem("ph.password")
  boot()
}
export function service(action) {
  if (action !== "断开全部连接") {
    if (action !== "Restart All") db.service = action === "启动服务"
    if (action === "Restart All") db.subs.forEach((s) => (s.offline = false))
    db.outs.forEach((o) => {
      o.down = o.unknown = false
      start(o)
    })
  }
  const errors = db.outs.filter((o) =>
    action === "断开全部连接" ? running(o) && o.unknown : state(o) === "启动失败",
  )
  const msg =
    action +
    "完成" +
    (errors.length
      ? "，部分失败 · " +
        errors.map(label).join("、") +
        (action === "断开全部连接" ? " 控制接口异常" : " 内部入口不可用")
      : "")
  log("服务", msg, errors.length ? "bad" : "")
  return msg
}
export function version(action, target) {
  db.previous = action === "降级" ? "" : db.version
  db.version =
    action === "降级"
      ? target
      : action === "安装"
        ? "v1.19.12"
        : "v1.19." + (Number(db.version.split(".").pop()) + 1)
  service("Restart All")
  log("内核", action + "完成 · " + db.version)
}
export function save(list, item, data, kind) {
  if (item) Object.assign(item, data)
  else {
    item = { ...data, id: ++db.seq }
    list.push(item)
  }
  log(kind, "已保存 " + label(item))
  return item
}
export function remove(list, item, kind) {
  let used = []
  if (list === db.subs) used = db.outs.filter((o) => o.pool.some((id) => node(id).source === item.id))
  if (list === db.nodes) used = refs(item.id)
  if (list === db.ins && item.out) used = [out(item.out)]
  if (list === db.outs) used = bindings(item.id)
  check(!used.length, "无法删除，请先解除引用 · " + used.map(label).join("、"))
  if (list === db.subs) db.nodes = db.nodes.filter((n) => n.source !== item.id)
  check(list.includes(item), "数据已更新，请重新打开")
  list.splice(list.indexOf(item), 1)
  log(kind, "已删除 " + label(item))
}
export function saveIn(item, data) {
  data.host = inboundHost
  const old = out(item?.out)
  const next = out(data.out)
  const changed =
    !item ||
    ["port", "host", "type", "out"].some((k) => item[k] !== data[k]) ||
    data.reauth ||
    JSON.stringify(item.config) !== JSON.stringify(data.config)
  save(db.ins, item, data, "入站")
  if (changed)
    new Set([old, next]).forEach((o) => {
      if (o) start(o)
    })
}
export function saveOut(item, data) {
  const restart =
    !item ||
    item.type !== data.type ||
    item.pool.length !== data.pool.length ||
    item.pool.some((id) => !data.pool.includes(id))
  const change = !restart && data.type === "MANUAL" && item.def !== data.def && running(item)
  if (change) {
    check(!item.unknown, "切换结果未知，请重启实例后重试")
    check(ready(node(data.def)), "切换失败，Provider 不可用，保留原选择")
    log("选路", label(item) + " · " + endpoint(item) + " → " + label(node(data.def)))
    select(item, data.def)
  }
  const o = save(db.outs, item, data, "出站")
  if (restart) start(o)
  if (state(o) === "启动失败") return "配置已保存，Gateway 启动失败，关联入站未监听"
}
function invalidate(n) {
  Object.assign(n, { time: 0, status: "未知", reason: "", ms: null, due: Date.now() })
  for (const o of refs(n.id)) if (o.current === n.id) select(o, n.id)
}
export function saveNode(item, data) {
  const n = save(db.nodes, item, { ...data, source: 0 }, "节点")
  invalidate(n)
}
export function settings(data) {
  const clear = ["url", "code", "timeout"].some((k) => data[k] !== db.settings[k])
  db.settings = data
  if (clear) db.nodes.forEach(invalidate)
  log("设置", "检测参数已保存" + (clear ? "，旧结果已清除" : ""))
}
function matches(text, name) {
  const words = text
    .toLowerCase()
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean)
  return { empty: !words.length, hit: words.some((w) => name.toLowerCase().includes(w)) }
}
export function sync(s, full) {
  const now = Date.now()
  function fail(reason) {
    if (full) s.error = reason
    log("订阅", label(s) + " · " + reason, "bad")
    return reason + "，保留上次数据"
  }
  if (s.expiry && s.expiry < now) return fail("下载失败 · 订阅已过期")
  if (full && !db.version) return fail("校验失败 · 请先安装内核")
  let result = "流量与到期时间已刷新"
  if (full) {
    const rev = s.sync ? s.rev + 1 : 0
    const data = catalog({ ...s, rev }).filter((n) => {
      const inc = matches(s.include, n.name)
      return (inc.empty || inc.hit) && !matches(s.exclude, n.name).hit
    })
    if (!data.length) return fail("过滤后无有效节点")
    const old = members(s.id)
    const removed = old.filter((n) => !data.some((x) => x.name === n.name)).map((n) => n.id)
    let added = 0,
      modified = 0
    const affected = []
    for (const row of data) {
      let n = old.find((x) => x.name === row.name)
      if (!n) {
        n = { ...row, id: ++db.seq, source: s.id }
        db.nodes.push(n)
        invalidate(n)
        added++
      } else if (n.port !== row.port) {
        Object.assign(n, row)
        invalidate(n)
        modified++
        affected.push(...refs(n.id).map(label))
      }
    }
    s.offline = false
    db.nodes = db.nodes.filter((n) => !removed.includes(n.id))
    for (const o of db.outs) {
      if (!o.pool.some((id) => removed.includes(id))) continue
      o.pool = o.pool.filter((id) => !removed.includes(id))
      if (!o.pool.includes(o.def)) o.def = o.pool[0] || 0
      start(o)
      affected.push(label(o) + (o.pool.length ? "" : "（空池）"))
    }
    Object.assign(s, { sync: now, rev, error: "", offline: false })
    result = `同步完成 · 新增 ${added}，修改 ${modified}，删除 ${removed.length}，跳过 0`
    if (affected.length) result += " · 影响 " + [...new Set(affected)].join("、")
  }
  Object.assign(s, {
    refresh: now,
    total: s.total || 200,
    expiry: s.expiry || now + 30 * 86400000,
    down: Math.min((s.total || 200) - 1, (s.down || 0) + 0.5),
    up: s.up || 1,
  })
  log("订阅", label(s) + " · " + result)
  return result
}

// Only this 5-second decision loop consumes results. Probes never switch an exit.
function auto() {
  for (const o of db.outs) {
    if (o.type !== "AUTO" || !running(o) || o.unknown) continue
    const n = node(o.current)
    if (n.time > o.seen) {
      o.seen = n.time
      if (n.status === "失败") o.count++
      if (n.status === "成功") o.count = 0
    }
    const best = o.pool.find(
      (id) => id !== o.def && id !== n.id && ready(node(id)) && node(id).status === "成功",
    )
    const lost = o.count >= db.settings.threshold || !ready(n)
    const target =
      lost || n.id === o.def
        ? best || o.def
        : best && o.pool.indexOf(best) < o.pool.indexOf(n.id)
          ? best
          : n.id
    o.blocked = !ready(node(target))
    if (target !== n.id && !o.blocked) {
      log(
        "选路",
        label(o) + (lost ? " 故障切换" : " 优先级回切") + " · " + label(n) + " → " + label(node(target)),
      )
      select(o, target)
    }
  }
}
const queue = new Map(),
  busy = new Set()
export const testing = (id) => busy.has(id) || queue.has(id)
export function test(nodes, via = "人工") {
  for (const n of nodes) if (!busy.has(n.id)) queue.set(n.id, via)
  pump()
}
function pump() {
  while (queue.size && busy.size < db.settings.limit) {
    const [id, via] = queue.entries().next().value
    queue.delete(id)
    const n = node(id)
    if (!n) continue
    const basis = n.due,
      config = db.settings
    busy.add(id)
    setTimeout(
      () => {
        if (node(id) !== n) {
          if (!node(id)) busy.delete(id)
          pump()
          return
        }
        busy.delete(id)
        if (n.due === basis && config === db.settings) {
          const fail = n.simFail ?? id % 11 === 0
          const reason = !ready(n)
            ? "Provider 不可用"
            : fail
              ? "请求超时"
              : config.code !== 204
                ? "状态码 204 与期望不符"
                : ""
          Object.assign(n, {
            status: !ready(n) ? "未知" : reason ? "失败" : "成功",
            via,
            reason,
            ms: reason ? null : Math.floor(18 + Math.random() * 176),
            time: Date.now(),
          })
          if (via === "人工" || reason)
            log("检测", label(n) + " · " + (reason || n.ms + " ms"), reason ? "bad" : "")
        }
        pump()
        update()
      },
      250 + Math.random() * 480,
    )
  }
}
let pending
function update() {
  if (pending) return
  pending = setTimeout(() => {
    pending = null
    persist()
    window.dispatchEvent(new Event("runtime"))
  }, 160)
}
export function simulate(n, fail) {
  n.simFail = fail
  test([n])
}
// Keep one active scheduler when switching between tabs.
window.addEventListener("storage", (event) => {
  if (event.key !== key || !event.newValue) return
  queue.clear()
  busy.clear()
  db = loadDemo(event.newValue)
  if (!document.hidden) window.dispatchEvent(new Event("runtime"))
})
if (!localStorage.getItem(key)) boot()
else persist()
for (const n of db.nodes) n.due = Date.now()
setInterval(() => {
  if (document.hidden) return
  const due = db.nodes.filter((n) => {
    const pools = refs(n.id)
    const period = pools.some((o) => o.current === n.id) ? "active" : pools.length ? "standby" : "idle"
    return ready(n) && !testing(n.id) && Date.now() - (n.time || n.due) > db.settings[period] * 1000
  })
  if (due.length) test(due, "定时")
}, 1000)
setInterval(() => {
  if (document.hidden) return
  const before = JSON.stringify(db.outs)
  auto()
  if (before !== JSON.stringify(db.outs)) update()
}, 5000)
