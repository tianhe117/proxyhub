import {
  db,
  persist,
  out,
  node,
  bindings,
  protocols,
  label,
  source,
  running,
  blocked,
  endpoint,
  direct,
  failed,
  check,
  saveIn,
  saveOut,
  remove,
} from "../api.js"
import {
  $,
  mobile,
  esc,
  btn,
  add,
  tag,
  status,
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
  nodeTitle,
  options,
} from "../ui.js"
import { health, probe } from "./sources.js"

const input = (id) => db.ins.find((i) => i.id === id)
const choices = () => [
  [0, "未绑定"],
  ...db.outs.map((o) => [o.id, label(o) + (!direct(o) && !o.pool.length ? " · 空池" : "")]),
]
const describe = (i) => esc(i.name) + subtext(i.type + " · #" + i.id)
const addr = (i) => i.host + ":" + i.port
const listen = (o) => (running(o) ? tag("监听中", "ok") : tag("未监听"))
export function inbounds() {
  $("#page").innerHTML =
    `<section class="panel">${title("用户入站", db.ins.length, add("input", "新建入站"))}${table(
      ["名称 / 协议", "端口", "认证", "绑定出站", "状态", "操作"],
      db.ins.map((i) => [
        describe(i),
        i.port,
        i.type === "VMess" ? "UUID" : i.type === "Shadowsocks" ? "密码" : i.auth ? "用户名 / 密码" : "无",
        esc(out(i.out)?.name || "未绑定"),
        listen(out(i.out)),
        btn("input", "编辑", i.id, "link") + btn("removeIn", "删除", i.id, "plain bad"),
      ]),
    )}</section>`
}
actions.removeIn = (id) => del(input(id), () => remove(db.ins, input(id), "入站"))
const ciphers = [
  "aes-256-gcm",
  "aes-128-gcm",
  "aes-192-gcm",
  "chacha20-ietf-poly1305",
  "xchacha20-ietf-poly1305",
]
const supportsUdp = (type) => ["Mixed", "SOCKS5", "Shadowsocks"].includes(type)

function listenerFields(type, current) {
  const config = current?.config ?? {}
  const keep = current?.auth ? 'placeholder="留空保留原值"' : "required"
  if (type === "VMess") {
    return `<div class="secret-field">${field("uuid", "UUID", "", "text", keep)}${btn("generateUUID", "生成")}</div>
      ${field("alterId", "alterId", config.alterId ?? 0, "number", "required min=0 step=1")}
      ${pick(
        "network",
        "传输方式",
        [
          ["tcp", "TCP"],
          ["ws", "WebSocket"],
        ],
        config.network,
      )}
      ${field("wsPath", "WS Path", config.wsPath ?? "/")}`
  }
  const udp = supportsUdp(type)
    ? `<label class="inline"><input type="checkbox" name="udp" ${config.udp === false ? "" : "checked"}>启用 UDP</label>`
    : ""
  if (type === "Shadowsocks") {
    return pick("cipher", "加密方式", ciphers, config.cipher) + passwordField(keep) + udp
  }
  const modes = ["无认证", "设置认证"]
  if (current?.auth) modes.unshift("保留原认证")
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
  $("dialog [name=uuid]").value = crypto.randomUUID()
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
      return { alterId, network, wsPath: f.wsPath }
    }
    return { alterId, network }
  }
  const config = supportsUdp(f.type) ? { udp: f.udp === "on" } : {}
  if (f.type === "Shadowsocks") config.cipher = f.cipher
  if (f.mode === "设置认证") check(f.username.trim(), "请输入用户名")
  return config
}

actions.input = (id) => {
  const i = input(id)
  const form = modal(
    i ? "编辑入站" : "新建入站",
    `${field("name", "名称", i?.name)}
    ${pick("type", "协议", protocols, i?.type)}
    ${field("port", "端口（1～9999）", i?.port, "number", "required min=1 max=9999 step=1")}
    <div id="listenerFields"></div>
    ${hint((i ? "保存后保留原路由，修改监听或认证可能中断连接。" : "新建入站默认不监听，请在路由页绑定出站。") + "演示不保存用户名、密码或 UUID。")}`,
    "保存",
    (f) => {
      const port = Number(f.port)
      check(f.name.trim(), "请输入名称")
      check(Number.isInteger(port) && port >= 1 && port <= 9999, "端口必须是 1～9999 的整数")
      check(port !== 8080, "端口与 Web 服务冲突")
      check(!db.ins.some((x) => x !== i && x.port === port), "端口已被其他入站使用")
      check(protocols.includes(f.type), "不支持该入站协议")
      const config = listenerConfig(f)
      const auth = f.mode !== "无认证"
      saveIn(i, {
        name: f.name.trim(),
        type: f.type,
        port,
        auth,
        config,
        reauth: Boolean(f.password || f.uuid || i?.auth !== auth),
        out: i?.out ?? 0,
      })
      return i ? "已保存，路由绑定不变" : "入站已创建，请在路由页绑定出站"
    },
  )
  function renderProtocol() {
    const type = form.elements.type.value
    $("#error").textContent = ""
    $("#listenerFields").innerHTML = listenerFields(type, i?.type === type ? i : null)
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
}
const boundOutput = (o) =>
  o ? btn("openOutput", esc(o.name), o.id, "link") + (direct(o) ? "" : subtext(o.type)) : "未绑定"
const currentNode = (o) => (running(o) && !direct(o) && !o.unknown ? node(o.current) : null)
function actualExit(o) {
  const n = currentNode(o)
  return esc(endpoint(o)) + (n ? subtext(esc(source(n)) + " · #" + n.id) : "")
}

function compactRoutes() {
  return (
    db.ins
      .map((i) => {
        const o = out(i.out)
        const n = currentNode(o)
        const content = `<strong>${esc(i.name)}</strong>${status(o)}
      <span>${o ? esc(o.name) : "—"}${o && !direct(o) ? " → " + esc(endpoint(o)) : ""}</span>
      ${n ? health(n) : "<span>—</span>"}`
        return o && !direct(o)
          ? btn("openOutput", content, o.id, "compact-route")
          : `<div class="compact-route">${content}</div>`
      })
      .join("") || empty("暂无入站")
  )
}

function compactOutputs(expanded) {
  const outputs = db.outs.filter((o) => !direct(o))
  return (
    outputs
      .map((o) => {
        const open = expanded.has(o.id)
        const n = currentNode(o)
        const summary = n ? health(n) : ""
        return `<section class="compact-output ${o.type === "MANUAL" ? "manual-pool" : ""}">
      <div class="output-head">
        <button type="button" class="plain group-toggle" id="out-${o.id}" data-act="toggleOutput" data-id="${o.id}" aria-expanded="${open}">
          <span><strong>${esc(o.name)}</strong>${tag(o.type, o.type === "AUTO" ? "auto" : "manual")}
          <small>${esc(endpoint(o))} · ${o.pool.length} 个节点</small></span>
        </button>
        <div>${status(o)}${summary}</div>
      </div>
      ${open ? expandedPool(o) : ""}
    </section>`
      })
      .join("") || empty("暂无出站")
  )
}

export function routeOverview() {
  if (mobile.matches) return compactRoutes()
  if (!db.ins.length) return empty('暂无入站，<a href="#inbounds">前往创建入站</a>')
  return table(
    ["入站", "监听地址", "监听状态", "绑定出站", "实际出口", "节点检测"],
    db.ins.map((i) => {
      const o = out(i.out)
      const n = currentNode(o)
      return [
        describe(i),
        addr(i),
        listen(o),
        boundOutput(o),
        o && (!running(o) || o.unknown || blocked(o)) ? status(o) : actualExit(o),
        n ? health(n) : "—",
      ]
    }),
  )
}

export function routes() {
  $("#page").innerHTML = `<section class="panel">${title("路由绑定", db.ins.length)}
    ${table(
      ["入站", "监听", "绑定出站", "实际出口", "操作"],
      db.ins.map((i) => {
        const o = out(i.out)
        return [
          esc(i.name) + subtext(addr(i)),
          listen(o),
          boundOutput(o),
          actualExit(o),
          btn("bind", o ? "改绑" : "绑定", i.id, "link") +
            (o ? btn("unbind", "解绑", i.id, "plain bad") : ""),
        ]
      }),
    )}${hint("未绑定或绑定空池时不监听。直连需要明确绑定 DIRECT。多个入站可共享同一出口。")}</section>`
}
actions.bind = (id) => {
  const i = input(id)
  modal(
    "绑定出站",
    pick("out", esc(label(i)), choices().slice(1), i.out) + hint("保存后立即应用，可能中断相关出站的连接。"),
    "保存",
    (f) => {
      if (+f.out !== i.out) saveIn(i, { ...i, out: +f.out, reauth: false })
    },
  )
}
actions.unbind = (id) => {
  const i = input(id)
  confirmAction(
    "解除绑定",
    `解除 ${label(i)} 与 ${label(out(i.out))} 的绑定？此入站将停止监听，相关连接可能中断。`,
    () => {
      saveIn(i, { ...i, out: 0, reauth: false })
      return "已解除绑定"
    },
    "解绑",
  )
}
const role = (o) => (o.type === "AUTO" ? "保底" : "默认")
const names = (o) => esc(bindings(o.id).map(label).join("、") || "无")
function expandedPool(o) {
  const auto = o.type === "AUTO"
  const issue = o.down
    ? "Gateway 监听失败，可通过 Restart All 重试。"
    : o.unknown
      ? "控制接口查询失败，实际出口未知。"
      : failed(o)
        ? "全组不可用，仍保留原路由，不自动直连。"
        : ""
  const info = `<div class="line"><div>关联入站 · ${names(o)}</div>${direct(o) ? "" : btn("outputConfig", "名称与类型", o.id, "link")}</div>`
  if (mobile.matches) {
    if (!o.pool.length) return hint("节点池为空")
    return (issue ? hint(issue) : "") + poolTable(o)
  }
  if (direct(o)) return info + subtext("全局唯一直连出站，无需节点池。")
  if (!o.pool.length) return info + subtext("节点池为空，点击编辑添加成员。")
  return (
    info +
    (issue ? hint(issue) : "") +
    subtext(
      auto
        ? `普通节点按顺序优先使用，保底节点不参与排序选路。连续失败 ${o.count || 0} / ${db.settings.threshold}`
        : "排序仅改变显示顺序，切换节点会同时更新默认选择。",
    ) +
    poolTable(o)
  )
}
function poolTable(o) {
  const auto = o.type === "AUTO"
  return table(
    ["顺序", "节点 / 来源", "检测结果", "用途", "操作"],
    o.pool.map((n, index) => {
      const key = o.id + "-" + n
      const badges =
        (n === o.def ? tag(role(o), "auto") : "") +
        (n === o.current && running(o) && !o.unknown ? tag("当前", "ok") : "")
      const move =
        (index ? btn("up", "上移", key, "link") : "") +
        (index < o.pool.length - 1 ? btn("down", "下移", key, "link") : "")
      const choose = !auto && n !== o.def ? btn("switch", running(o) ? "切换" : "设为默认", key, "link") : ""
      return [
        index + 1,
        nodeTitle(node(n)),
        health(node(n)),
        badges || (mobile.matches ? "" : "—"),
        `<div class="actions">${move}${choose}</div>`,
      ]
    }),
  )
}

function setExpanded(id, open) {
  const ids = new Set(db.expandedOutputs)
  if (open) ids.add(id)
  else ids.delete(id)
  db.expandedOutputs = db.outs.filter((o) => ids.has(o.id)).map((o) => o.id)
  persist()
}

let focusOutput
export function outbounds() {
  const expanded = new Set(db.expandedOutputs)
  if (mobile.matches) {
    $("#page").innerHTML = compactOutputs(expanded)
  } else {
    $("#page").innerHTML =
      `<section class="panel">${title("出站管理", db.outs.length, add("output", "新建出站"))}
  ${table(
    ["名称 / 类型", "节点池", "默认 / 保底", "当前出口", "状态", "操作"],
    db.outs.map((o) => [
      `<button type="button" class="plain group-toggle" id="out-${o.id}" data-act="toggleOutput" data-id="${o.id}" aria-expanded="${expanded.has(o.id)}">${esc(o.name)}</button>` +
        subtext(o.type + " · #" + o.id),
      direct(o) ? "—" : o.pool.length,
      o.def ? esc(node(o.def).name) + subtext(role(o) + " · #" + o.def) : "—",
      actualExit(o),
      status(o) + (failed(o) ? subtext("全组不可用") : ""),
      direct(o)
        ? "—"
        : `<div class="actions">${o.pool.length ? btn("poolTest", "检测节点", o.id, "link") : '<button disabled class="link">检测节点</button>'}${btn("output", "编辑", o.id, "link")}${btn("removeOut", "删除", o.id, "plain bad")}</div>`,
    ]),
  )}</section>`
    for (const o of db.outs) {
      if (!expanded.has(o.id)) continue
      const row = $("#out-" + o.id).closest("tr")
      const details = document.createElement("tr")
      details.className = "expanded-row"
      const cell = details.insertCell()
      cell.colSpan = row.cells.length
      cell.innerHTML = expandedPool(o)
      row.after(details)
    }
  }
  for (const o of db.outs) {
    if (!expanded.has(o.id) || !currentNode(o)) continue
    const button = $("#out-" + o.id)
    const detail = mobile.matches
      ? button?.closest(".compact-output")
      : button?.closest("tr").nextElementSibling
    detail?.querySelector("tbody")?.rows[o.pool.indexOf(o.current)]?.setAttribute("aria-current", "true")
  }
  if (focusOutput) {
    const target = $("#out-" + focusOutput)
    focusOutput = null
    requestAnimationFrame(() => target?.scrollIntoView({ block: "start" }))
  }
}
actions.removeOut = (id) => del(out(id), () => remove(db.outs, out(id), "出站"))
actions.toggleOutput = (id, button) => {
  setExpanded(id, button.getAttribute("aria-expanded") !== "true")
  outbounds()
  $("#out-" + id).focus({ preventScroll: true })
}
actions.openOutput = (id) => {
  setExpanded(id, true)
  focusOutput = id
  location.hash = "outbounds"
}
actions.poolTest = (id) => {
  const o = out(id)
  probe(o.pool.map(node))
  setExpanded(id, true)
  outbounds()
}
actions.outputConfig = (id) => {
  const o = out(id)
  modal(
    "名称与类型",
    field("name", "名称", o.name) +
      pick("type", "类型", ["MANUAL", "AUTO"], o.type) +
      hint("修改类型会重启运行中的 Gateway，保留成员顺序和绑定。关联入站 · " + names(o)),
    "保存",
    (f) => {
      check(f.name.trim(), "请输入名称")
      return saveOut(o, { name: f.name.trim(), type: f.type, pool: o.pool, def: o.def })
    },
  )
}
for (const action of ["up", "down"]) {
  actions[action] = (key) => {
    const [id, n] = key.split("-").map(Number)
    const o = out(id)
    const pool = [...o.pool]
    const index = pool.indexOf(n)
    const next = index + (action === "up" ? -1 : 1)
    if (index < 0 || next < 0 || next >= pool.length) return
    pool.splice(index, 1)
    pool.splice(next, 0, n)
    saveOut(o, { name: o.name, type: o.type, pool, def: o.def })
    persist()
    outbounds()
    $(`[data-act="${action}"][data-id="${key}"]`)?.focus({ preventScroll: true })
  }
}
actions.switch = (key) => {
  const [id, def] = key.split("-").map(Number),
    o = out(id)
  confirmAction(
    "切换默认节点",
    `切换至 ${label(node(def))}。${running(o) ? "将断开以下入站的连接 · " + bindings(id).map(label).join("、") : "未运行，仅保存默认选择。"}`,
    () => saveOut(o, { name: o.name, type: o.type, pool: o.pool, def }) || "默认节点已更新",
    "切换",
  )
}
let pool, def, editingOutput
actions.output = (id) => {
  const o = out(id)
  editingOutput = o
  pool = [...(o?.pool || [])]
  def = o?.def || 0
  const form = modal(
    o ? "编辑出站 · " + o.name : "新建出站",
    `${o ? hint("成员变化将重启运行中的 Gateway。手动切换会断开已有连接。关联入站 · " + names(o)) : field("name", "名称") + pick("type", "类型", ["MANUAL", "AUTO"])}
    <div id="pool"></div><h3>添加成员</h3>
    <div class="filters"><input type="search" id="match" placeholder="搜索节点名称"><select id="origin" aria-label="筛选来源">${options([["", "全部来源"], [0, "自建"], ...db.subs.map((s) => [s.id, s.name])])}</select></div>
    <div id="available"></div>`,
    "保存",
    (f) => {
      const name = o?.name ?? f.name.trim()
      check(name, "请输入名称")
      return saveOut(o, { name, type: o?.type ?? f.type, pool: [...pool], def })
    },
    true,
  )
  if (!o) form.elements.type.onchange = drawPool
  $("#match").oninput = available
  $("#origin").onchange = available
  drawPool()
}
function available() {
  const q = $("#match").value.toLowerCase(),
    src = $("#origin").value
  $("#available").innerHTML =
    db.nodes
      .filter((n) => !pool.includes(n.id) && (!src || n.source === +src) && n.name.toLowerCase().includes(q))
      .map(
        (n) =>
          `<div class="member"><div>${nodeTitle(n)}</div>${health(n)}${btn("join", "添加", n.id, "link")}</div>`,
      )
      .join("") || empty("无可添加节点")
}
function drawPool() {
  const auto = (editingOutput?.type ?? $('dialog [name="type"]').value) === "AUTO"
  $("#pool").innerHTML =
    title("节点池", pool.length) +
    subtext(
      auto ? "选择保底节点，其余按从上到下的顺序优先使用。" : "选择默认节点，保存后运行中的出站将立即切换。",
    ) +
    pool
      .map(
        (
          n,
        ) => `<div class="member"><label class="inline"><input type="radio" name="default" value="${n}" ${n === def ? "checked" : ""}><span>${nodeTitle(node(n))}</span></label>
      ${btn("leave", "移除", n, "plain bad")}</div>`,
      )
      .join("")
  $("#pool").onchange = (e) => {
    def = +e.target.value
  }
  available()
}
actions.join = (id) => {
  pool.push(id)
  def ||= id
  drawPool()
}
actions.leave = (id) => {
  pool = pool.filter((n) => n !== id)
  if (id === def) def = pool[0] || 0
  drawPool()
}
