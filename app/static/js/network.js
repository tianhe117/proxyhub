import { subscriptionOverview, subscriptions } from "./subscriptions.js"
import { nodes, health } from "./nodes.js"
import { outbounds } from "./outbounds.js"
import { api, label, useRevision, page } from "./api.js"
import {
  $,
  mobile,
  esc,
  btn,
  add,
  tag,
  subtext,
  title,
  table,
  empty,
  actions,
  modal,
  del,
  confirmAction,
  field,
  pick,
  hint,
  toast,
  refresh,
  dialog,
  error,
} from "./ui.js"

// A progress update must not replace the pressed button before click dispatch.
export let pressed
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest("#page button")) return
  pressed = new Promise((resolve) => {
    const release = () => {
      window.removeEventListener("pointerup", release)
      window.removeEventListener("pointercancel", release)
      window.removeEventListener("blur", release)
      pressed = null
      setTimeout(resolve, 0)
    }
    for (const name of ["pointerup", "pointercancel", "blur"]) window.addEventListener(name, release)
  })
})
export let data
let seq = 0
let renderedMinute
const names = { mixed: "Mixed", http: "HTTP", socks5: "SOCKS5", shadowsocks: "Shadowsocks", vmess: "VMess" }
const states = {
  unbound: "未绑定",
  stopped: "服务已停止",
  empty: "空池",
  failed: "启动失败",
  blocked: "转发阻断",
  unknown: "未知",
  direct: "直连",
}
export const status = (o) =>
  tag(
    o.state === "direct" || o.state === "selected" ? "运行中" : states[o.state],
    ["failed", "blocked", "unknown"].includes(o.state) ? "bad" : o.running ? "ok" : "",
  )
const input = (id) => data.inbounds.find((i) => i.id === id)
const listen = (i) => (i.listening ? tag("监听中", "ok") : tag("未监听"))
const addr = (i) => "0.0.0.0:" + i.port
const describe = (i) => esc(i.name) + subtext(names[i.protocol] + " · #" + i.id)
const check = (ok, msg) => {
  if (!ok) throw Error(msg)
}

export async function network(auto = false) {
  const order = ++seq
  const next = await api("/dashboard")
  if (pressed) await pressed
  if (order !== seq || dialog.open || (auto && getSelection().toString())) return
  // An already-running 0.2 service can serve the updated static files before restart.
  if (!Array.isArray(next.subscriptions)) {
    if (page === "subscriptions") {
      $("#page").innerHTML = hint(
        "当前管理进程尚未支持订阅。请使用新版程序启动独立目录，或备份数据并重启管理服务。",
      )
      return
    }
    next.subscriptions = []
  }
  const minute = Math.floor(Date.now() / 60000)
  const updateTime = ["dashboard", "subscriptions"].includes(page) && renderedMinute !== minute
  if (auto && !updateTime && JSON.stringify(data) === JSON.stringify(next)) return
  renderedMinute = minute
  data = useRevision(next)
  const y = scrollY
  ;({ dashboard, routes, inbounds, outbounds, nodes, subscriptions })[page]()
  window.scrollTo(0, y)
}

if (["dashboard", "inbounds", "routes", "outbounds", "nodes", "subscriptions"].includes(page)) {
  setInterval(() => {
    if (!document.hidden && !dialog.open) network(true).catch(error)
  }, 5000)
}

function dashboard() {
  const d = data,
    s = d.stats
  const titles = {
    stopped: "代理服务已停止",
    running: "代理服务运行中",
    no_core: "等待安装内核",
    idle: "服务已开启 · 暂无监听",
    partial: "代理服务部分异常",
  }
  const stats = [
    ["inbounds", "入站", s.inbounds.listening + " 个监听中"],
    ["outbounds", "出站", s.outbounds.running + " 个运行中"],
    ["nodes", "节点", s.nodes.healthy + " 个健康"],
    ["subscriptions", "订阅", s.subscriptions.failed + " 个同步异常"],
  ]
  $("#page").innerHTML = `<section class="hero ${d.service_enabled ? "" : "off"}"><div>
    <div class="heroTitle"><span class="light"></span>${titles[d.service_state]}</div>
    <div class="metrics"><span>Mihomo ${esc(d.core.version || "未安装")}</span><span>Provider <b>${d.providers.running} / ${d.providers.total}</b></span><span>Gateway <b>${d.gateways.running}</b></span></div></div>
    <div class="actions">${btn("service", d.service_enabled ? "停止服务" : "启动服务", d.service_enabled ? "stop" : "start")}${d.core.managed && d.core.installed ? btn("service", "Restart All", "restart-all") : ""}${d.auto_interval ? btn("disconnect", "断开全部连接") : ""}</div></section>
    ${!d.core.installed ? hint('请先安装 Mihomo。<a href="/settings#core">前往内核管理 →</a>') : ""}
    ${d.errors.map((e) => hint(esc(e))).join("")}
    <div class="stats">${stats.map(([key, name, desc]) => {
      const content = `<span>${name}</span><strong>${s[key].total}</strong><small>${desc}</small>`
      return mobile.matches
        ? `<div class="panel stat">${content}</div>`
        : `<a href="/${key}" class="panel stat">${content}</a>`
    }).join("")}</div>
    ${subscriptionOverview(d.subscriptions)}
    <section class="panel overview">${title("路由概览", d.routes.length)}${overview()}</section>`
}
export async function impact(method, path, body = {}) {
  const result = await api("/impact", "POST", { method, path, body })
  const affected = result.affected.inbounds.map(label).join("、")
  return { ...result, message: result.message + (affected ? " 关联入站 · " + affected : "") }
}
export async function waitTask(id, progress = () => {}) {
  while (true) {
    const t = await api("/tasks/" + id)
    progress(t)
    if (t.result) return t.result
    await new Promise((resolve) => setTimeout(resolve, 250))
  }
}
actions.disconnect = () => actions.service("disconnect-all")
actions.service = async (action) => {
  const path = "/service/" + action
  async function run(token) {
    const t = await api(path, "POST", {}, token)
    const result = await waitTask(t.task_id)
    if (result.status !== "success") return result.message || result.errors.map((e) => e.message || e).join("、")
    if (action === "restart-all") return result.message
    if (action === "disconnect-all") return "已断开全部连接"
    return action === "stop" ? "服务已停止" : "服务已开启"
  }
  if (action === "start") {
    toast(await run())
    refresh()
  } else {
    const scope = await impact("POST", path)
    const title = action === "restart-all" ? "Restart All" : action === "stop" ? "停止服务" : "断开全部连接"
    confirmAction(title, scope.message, () => run(scope.confirmation), title)
  }
}
function bound(o) {
  if (!o) return "未绑定"
  if (mobile.matches && o.type === "DIRECT") return "DIRECT"
  const cls = mobile.matches ? "compact-route" : ""
  return `<a class="${cls}" href="/outbounds#outbound-${o.id}">${esc(o.name)}</a>` + subtext(o.type)
}
function actual(row) {
  if (row.exit.state === "selected")
    return esc(row.exit.name) + subtext(esc(row.exit.source_name) + " · #" + row.exit.current_node_id)
  return esc(states[row.exit.state]) + (row.reason ? subtext(esc(row.reason)) : "")
}
function overview() {
  if (!data.routes.length)
    return empty(mobile.matches ? "暂无入站" : '暂无入站，<a href="/inbounds">前往创建入站</a>')
  const phone = mobile.matches
  const heads = phone ? ["入站"] : ["入站", "监听地址", "监听状态"]
  return table(
    [...heads, "绑定出站", "实际出口", "节点检测"],
    data.routes.map((r) => {
      const i = r.inbound
      const entry = phone
        ? [`<div class="route-entry"><span>${esc(i.name)}</span>${listen(r)}</div>${subtext(addr(i))}`]
        : [describe(i), addr(i), listen(r)]
      return [
        ...entry,
        bound(r.outbound),
        actual(r),
        health(data.nodes.find((n) => n.id === r.exit.current_node_id)),
      ]
    }),
  )
}
function routes() {
  $("#page").innerHTML = `<section class="panel">${title("路由绑定", data.routes.length)}
    ${table(
      ["入站", "监听", "绑定出站", "实际出口", "操作"],
      data.routes.map((r) => {
        const i = r.inbound,
          o = r.outbound
        return [
          esc(i.name) + subtext(addr(i)),
          listen(r),
          bound(o),
          actual(r),
          btn("bind", o ? "改绑" : "绑定", i.id, "link") +
            (o ? btn("unbind", "解绑", i.id, "plain bad") : ""),
        ]
      }),
    )}${hint("未绑定或绑定空池时不监听。直连需要明确绑定 DIRECT。多个入站可共享同一出口。")}</section>`
}
export function showImpact(form, method, path, body) {
  const target = $(".hint", form)
  target.textContent = "正在核对影响范围…"
  const seq = (target.dataset.seq = String(Number(target.dataset.seq || 0) + 1))
  impact(method, path, body)
    .then((result) => {
      if (form.isConnected && target.dataset.seq === seq) target.textContent = result.message
    })
    .catch(error)
}
actions.bind = (id) => {
  const i = input(id)
  const path = "/routes/" + id
  const choices = data.outbounds.map((o) => [
    o.id,
    label(o) + (o.type !== "DIRECT" && !o.members.length ? " · 空池" : ""),
  ])
  const form = modal(
    "绑定出站",
    pick("out", esc(label(i)), choices, i.outbound_id) + hint(""),
    "保存",
    async (f) => {
      await api(path, "PUT", { outbound_id: +f.out })
      return "绑定已保存"
    },
  )
  form.onchange = () => showImpact(form, "PUT", path, { outbound_id: +form.elements.out.value })
  form.onchange()
}
actions.unbind = (id) => {
  const i = input(id)
  confirmAction(
    "解除绑定",
    `解除 ${label(i)} 与 ${label(i.outbound)} 的绑定？此入站将停止监听，相关连接可能中断。`,
    async () => {
      await api("/routes/" + id, "PUT", { outbound_id: null })
      return "已解除绑定"
    },
    "解绑",
  )
}
function inbounds() {
  const auth = { user: "用户名 / 密码", uuid: "UUID", password: "密码", none: "无" }
  $("#page").innerHTML =
    `<section class="panel">${title("用户入站", data.inbounds.length, add("input", "新建入站"))}${table(
      ["名称 / 协议", "端口", "认证", "绑定出站", "状态", "操作"],
      data.inbounds.map((i) => [
        describe(i),
        i.port,
        auth[i.auth],
        esc(i.outbound?.name || "未绑定"),
        listen(i),
        btn("input", "编辑", i.id, "link") + btn("removeIn", "删除", i.id, "plain bad"),
      ]),
    )}</section>`
}
actions.removeIn = (id) => del(input(id), () => api("/inbounds/" + id, "DELETE"))

const ciphers = [
  "aes-256-gcm",
  "aes-128-gcm",
  "aes-192-gcm",
  "chacha20-ietf-poly1305",
  "xchacha20-ietf-poly1305",
]
const supportsUdp = (type) => ["Mixed", "SOCKS5", "Shadowsocks"].includes(type)

function listenerFields(type, current) {
  const config = current?.options ?? {}
  const keep = current && current.auth !== "none" ? 'placeholder="留空保留原值"' : "required"
  if (type === "VMess") {
    return `<div class="secret-field">${field("uuid", "UUID", "", "text", keep)}${btn("generateUUID", "生成")}</div>
      ${field("alterId", "alterId", config.alter_id ?? 0, "number", "required min=0 step=1")}
      ${pick(
        "network",
        "传输方式",
        [
          ["tcp", "TCP"],
          ["ws", "WebSocket"],
        ],
        config.network,
      )}
      ${field("wsPath", "WS Path", config.ws_path ?? "/")}`
  }
  const udp = supportsUdp(type)
    ? `<label class="inline"><input type="checkbox" name="udp" ${config.udp ? "checked" : ""}>启用 UDP</label>`
    : ""
  if (type === "Shadowsocks") {
    return pick("cipher", "加密方式", ciphers, config.cipher) + passwordField(keep) + udp
  }
  const modes = ["无认证", "设置认证"]
  if (current && current.auth !== "none") modes.unshift("保留原认证")
  return pick("mode", "认证方式", modes) + '<div id="credentials" hidden></div>' + udp
}

function passwordField(attrs) {
  return `<div class="secret-field">${field("password", "密码", "", "password", attrs)}${btn("showPassword", "显示")}</div>`
}
actions.showPassword = (_, button) => {
  const input = $("dialog [name=password]")
  input.type = input.type === "password" ? "text" : "password"
  button.textContent = input.type === "password" ? "显示" : "隐藏"
}
actions.generateUUID = () => {
  $("dialog [name=uuid]").value =
    crypto.randomUUID?.() ||
    "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (c) =>
      (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16),
    )
  $("#error").textContent = ""
}

function listenerConfig(f) {
  if (f.type === "VMess") {
    check(!f.uuid || /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(f.uuid.trim()), "UUID 格式错误")
    const alterId = Number(f.alterId)
    check(Number.isSafeInteger(alterId) && alterId >= 0, "alterId 应为非负整数")
    const network = f.network
    if (network === "ws") {
      check(/^\/[^\s]*$/.test(f.wsPath), "WS Path 必须以 / 开头且不含空白字符")
      return { uuid: f.uuid, alter_id: alterId, network, ws_path: f.wsPath }
    }
    return { uuid: f.uuid, alter_id: alterId, network }
  }
  const config = supportsUdp(f.type) ? { udp: f.udp === "on" } : {}
  if (f.type === "Shadowsocks") return { ...config, cipher: f.cipher, password: f.password }
  config.auth = { 设置认证: "set", 无认证: "none", 保留原认证: "keep" }[f.mode]
  if (f.mode === "设置认证") check(f.username.trim(), "请输入用户名")
  return { ...config, username: f.username, password: f.password }
}

actions.input = (id) => {
  const i = input(id)
  const form = modal(
    i ? "编辑入站" : "新建入站",
    `${field("name", "名称", i?.name)}
    ${pick("type", "协议", Object.values(names), names[i?.protocol])}
    ${field("port", "端口（1～9999）", i?.port, "number", "required min=1 max=9999 step=1")}
    <div id="listenerFields"></div>
    ${hint(i ? "保存后保留原路由，修改监听或认证可能中断连接。" : "新建入站默认不监听，请在路由页绑定出站。")}`,
    "保存",
    async (f) => {
      const protocol = Object.keys(names).find((k) => names[k] === f.type)
      const options = listenerConfig(f)
      await api(i ? "/inbounds/" + id : "/inbounds", i ? "PATCH" : "POST", {
        name: f.name,
        port: Number(f.port),
        protocol,
        options,
      })
      return i ? "已保存，路由绑定不变" : "入站已创建，请在路由页绑定出站"
    },
  )
  function renderProtocol() {
    const type = form.elements.type.value
    $("#error").textContent = ""
    $("#listenerFields").innerHTML = listenerFields(type, names[i?.protocol] === type ? i : null)
    const { network, wsPath, mode } = form.elements
    if (network) {
      network.onchange = () => {
        wsPath.disabled = network.value !== "ws"
        wsPath.closest("label").hidden = wsPath.disabled
      }
      network.onchange()
    }
    if (mode) {
      mode.onchange = () => {
        const credentials = $("#credentials")
        credentials.hidden = mode.value !== "设置认证"
        credentials.innerHTML = credentials.hidden
          ? ""
          : field("username", "用户名") + passwordField("required")
      }
    }
  }
  form.elements.type.onchange = renderProtocol
  renderProtocol()
  if (i?.outbound) showImpact(form, "PATCH", "/inbounds/" + id, {})
}
