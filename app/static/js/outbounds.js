import { api, label, useRevision } from "./api.js"
import { data, network, status, impact, showImpact } from "./network.js"
import { health, nodeTitle, probe } from "./nodes.js"
import {
  $,
  esc,
  mobile,
  btn,
  add,
  tag,
  title,
  table,
  empty,
  actions,
  modal,
  del,
  hint,
  subtext,
  field,
  pick,
  options,
  confirmAction,
} from "./ui.js"

const out = (id) => data.outbounds.find((o) => o.id === id)
const node = (id) => data.nodes.find((n) => n.id === id)
const direct = (o) => o.type === "DIRECT"
const auto = (o) => o.type === "AUTO"
const types = () => data.auto_interval ? ["MANUAL", "AUTO"] : ["MANUAL"]
const savedLabel = (o) => auto(o) ? "保底" : "默认"
const open = (id) => localStorage.getItem("output." + id) === "true"
const names = (o) => esc(o.inbounds.map(label).join("、") || "无")
const current = (o) => node(o.current_node_id)
const endpoint = (o) => (current(o) ? nodeTitle(current(o)) : o.state === "direct" ? "直连" : "—")
function compact(o) {
  const n = current(o)
  const expanded = open(o.id)
  return `<section class="compact-output ${auto(o) ? "" : "manual-pool"}">
    <button type="button" class="plain group-toggle output-head" id="outbound-${o.id}" data-act="toggleOutput" data-id="${o.id}" aria-expanded="${expanded}">
      <strong>${esc(o.name)}</strong>${tag(o.type, "auto")}${status(o)}
      <small><span>${n ? esc(n.name) : "—"}</span>${expanded ? "" : ` · ${o.members.length} 个节点`}</small>
      <span class="output-result">${health(n)}</span>
    </button>
    ${expanded ? expandedPool(o) : ""}</section>`
}
function poolSummary(o) {
  const failures = `连续失败 ${o.failure_count} / ${o.failure_threshold}`
  if (mobile.matches)
    return `<div class="pool-summary"><span>节点池 · ${o.members.length} 个节点</span>${auto(o) ? failures : ""}</div>`
  return subtext(auto(o)
    ? "普通节点按顺序优先使用，保底节点不参与排序选路。" + failures
    : "排序仅改变显示顺序，切换节点会同时更新默认选择。")
}
function compactMember(n, badges) {
  return esc(n.name) + subtext(
    `<span>${esc(n.source_name)}</span><span>#${n.id}</span>${badges}`,
  )
}
function expandedPool(o) {
  const info = mobile.matches
    ? ""
    : `<div class="line"><div>关联入站 · ${names(o)}</div></div>`
  const issue = [o.reason, o.switch_warning, o.all_failed && "全组不可用，仍保留原路由。"].filter(Boolean).join(" · ")
  if (direct(o)) return info + subtext("全局唯一直连出站，无需节点池。")
  if (!o.members.length)
    return info + (mobile.matches ? poolSummary(o) + subtext("节点池为空") : subtext("节点池为空，点击编辑添加成员。"))
  return (
    info +
    (issue ? hint(esc(issue)) : "") +
    poolSummary(o) +
    table(
      mobile.matches ? ["节点 / 来源", "检测结果", "操作"] : ["顺序", "节点 / 来源", "检测结果", "用途", "操作"],
      o.members.map((m, index) => {
        const n = node(m.id)
        const key = o.id + "-" + m.id
        const badges =
          (m.id === o.default_node_id ? tag(savedLabel(o), "auto") : "") +
          (m.id === o.current_node_id ? tag("当前", "ok") : "")
        const move =
          (index ? btn("up", "上移", key, "link") : "") +
          (index < o.members.length - 1 ? btn("down", "下移", key, "link") : "")
        const choose =
          !auto(o) && (m.id !== o.default_node_id || (o.running && m.id !== o.current_node_id))
            ? btn("switch", o.running ? "切换" : "设为默认", key, "link")
            : ""
        const controls = `<div class="actions">${move}${choose}</div>`
        if (mobile.matches) return [compactMember(n, badges), health(n), controls]
        return [index + 1, nodeTitle(n), health(n), badges || "—", controls]
      }),
    )
  )
}
function row(o) {
  return [
    `<button type="button" class="plain group-toggle" id="outbound-${o.id}" data-act="toggleOutput" data-id="${o.id}" aria-expanded="${open(o.id)}">${esc(o.name)}</button>` +
      subtext(o.type + " · #" + o.id),
    direct(o) ? "—" : o.members.length,
    o.default_node_id ? esc(node(o.default_node_id).name) + subtext(savedLabel(o) + " · #" + o.default_node_id) : "—",
    endpoint(o),
    status(o) + (o.all_failed ? subtext("全组不可用") : ""),
    direct(o)
      ? "—"
      : `<div class="actions">${o.members.length ? btn("poolTest", "检测节点", o.id, "link") : '<button disabled class="link">检测节点</button>'}${btn("output", "编辑", o.id, "link")}${btn("removeOut", "删除", o.id, "plain bad")}</div>`,
  ]
}
export function outbounds() {
  const list = data.outbounds
  const anchor = location.hash.match(/^#outbound-(\d+)$/)?.[1]
  if (anchor) localStorage.setItem("output." + anchor, "true")
  $("#page").innerHTML = mobile.matches
    ? list
        .filter((o) => !direct(o))
        .map(compact)
        .join("") || empty("暂无出站")
    : `<section class="panel">${title("出站管理", list.length, add("output", "新建出站"))}${table(["名称 / 类型", "节点池", "默认 / 保底", "当前出口", "状态", "操作"], list.map(row))}</section>`
  for (const o of list) {
    const button = $("#outbound-" + o.id)
    if (!button || !open(o.id)) continue
    let detail = button.closest(".compact-output")
    if (!mobile.matches) {
      detail = document.createElement("tr")
      detail.className = "expanded-row"
      const cell = detail.insertCell()
      cell.colSpan = 6
      cell.innerHTML = expandedPool(o)
      button.closest("tr").after(detail)
    }
    const index = o.node_ids.indexOf(o.current_node_id)
    if (index >= 0) detail.querySelector("tbody").rows[index].setAttribute("aria-current", "true")
  }
  if (anchor) {
    history.replaceState(null, "", "/outbounds")
    requestAnimationFrame(() => $("#outbound-" + anchor)?.scrollIntoView({ block: "start" }))
  }
}
window.addEventListener("checks", outbounds)
actions.toggleOutput = (id) => {
  localStorage.setItem("output." + id, !open(id))
  outbounds()
  $("#outbound-" + id).focus({ preventScroll: true })
}
actions.removeOut = (id) => del(out(id), () => api("/outbounds/" + id, "DELETE"))
actions.poolTest = (id) => {
  localStorage.setItem("output." + id, "true")
  outbounds()
  return probe({ scope: "outbound", outbound_id: id })
}
let moves = Promise.resolve()
for (const direction of ["up", "down"]) {
  actions[direction] = (key) => {
    const [id, node_id] = key.split("-").map(Number)
    moves = moves
      .catch(() => {})
      .then(async () => {
        try {
          await api("/outbounds/" + id + "/move", "POST", { node_id, direction })
        } finally {
          await network()
        }
        $(`[data-act="${direction}"][data-id="${key}"]`)?.focus({ preventScroll: true })
      })
    return moves
  }
}
async function saveSteps(steps, confirmation) {
  let saved = ""
  for (const [index, step] of steps.entries()) {
    let result
    try {
      result = await api(step.path, step.method, step.body, confirmation)
    } catch (err) {
      if (!saved) throw err
      return saved + step.label + "保存失败：" + err.message
    }
    if (result.status !== "success") {
      const message = result.message || result.errors.map((e) => e.message).join("、")
      const next = steps[index + 1]
      return saved + message + (next ? "。未提交" + next.label : "")
    }
    saved = step.label + "已保存。"
    confirmation = undefined
    useRevision(result)
  }
}

async function choose(steps) {
  const { path, body } = steps[0]
  const scope = await impact("PUT", path, body)
  const target = scope.affected.target
  const note = steps.length > 1 ? "。切换成功后再保存名称。" : ""
  confirmAction(
    "切换默认节点",
    label(target) + " · " + node(target.id).source_name + "。" + scope.message + note,
    async () => (await saveSteps(steps, scope.confirmation)) || (steps.length === 1 ? "默认节点已更新" : "已保存"),
    scope.affected.running ? "切换" : "设为默认",
  )
  return false
}
actions.switch = (key) => {
  const [id, node_id] = key.split("-").map(Number)
  return choose([{ method: "PUT", path: "/outbounds/" + id + "/selection", body: { node_id }, label: "默认节点" }])
}

function saveOutput(o, fields, members) {
  const path = "/outbounds/" + o.id
  const name = fields.name.trim()
  if (!name) throw Error("请输入出站名称")
  const patch = {}
  if (name !== o.name) patch.name = name
  if (fields.type !== o.type) patch.type = fields.type

  const ids = new Set(o.node_ids)
  const samePool = members.node_ids.length === ids.size && members.node_ids.every((id) => ids.has(id))
  const selectionChanged = samePool && members.default_node_id !== o.default_node_id
  const steps = []
  if (!samePool || selectionChanged) {
    const selection = auto(o) || fields.type === "AUTO" ? "保底节点" : "默认节点"
    steps.push({ method: "PUT", path: path + "/members", body: members, label: samePool ? selection : "节点池" })
  }
  if (patch.name || patch.type) {
    const label = [patch.name && "名称", patch.type && "类型"].filter(Boolean).join("和")
    steps.push({ method: "PATCH", path, body: patch, label })
  }
  if (!steps.length) return "未作修改"

  // Save a changed selection on the AUTO side of a conversion to avoid a live MANUAL switch.
  if (selectionChanged && patch.type === "AUTO") steps.reverse()
  if (selectionChanged && !auto(o) && !patch.type && o.running) return choose(steps)
  return saveSteps(steps)
}

let pool, def, poolType
actions.output = (id) => {
  const o = out(id)
  poolType = o?.type || "MANUAL"
  pool = [...(o?.node_ids || [])]
  def = o?.default_node_id
  const form = modal(
    o ? "编辑出站 · " + o.name : "新建出站",
    `${field("name", "名称", o?.name) + pick("type", "类型", types(), poolType)}
    ${o ? hint("") + subtext("成员变化将重启运行中的 Gateway。") : ""}
    <div id="pool"></div><h3>添加成员</h3>
    <div class="filters"><input type="search" id="match" placeholder="搜索节点名称"><select id="origin" aria-label="筛选来源">${options(
      [["", "全部来源"], ["self", "自建"], ...data.subscriptions.map((s) => [s.id, label(s)])],
    )}</select></div>
    <div id="available"></div>`,
    "保存",
    async (f) => {
      const body = { node_ids: pool, default_node_id: def || null }
      if (o) return saveOutput(o, f, body)
      await api("/outbounds", "POST", { ...body, name: f.name, type: f.type })
    },
    true,
  )
  form.elements.type.onchange = () => {
    poolType = form.elements.type.value
    if (o) showImpact(form, "PATCH", "/outbounds/" + id, { type: poolType })
    drawPool()
  }
  $("#match").oninput = available
  $("#origin").onchange = available
  form.elements.type.onchange()
}
function available() {
  const q = $("#match").value.toLowerCase(),
    src = $("#origin").value
  $("#available").innerHTML =
    data.nodes
      .filter(
        (n) =>
          !pool.includes(n.id) && (!src || String(n.source_id) === src) && n.name.toLowerCase().includes(q),
      )
      .map(
        (n) =>
          `<div class="member"><div>${nodeTitle(n)}</div>${health(n)}${btn("join", "添加", n.id, "link")}</div>`,
      )
      .join("") || empty("无可添加节点")
}
function drawPool() {
  $("#pool").innerHTML =
    title("节点池", pool.length) +
    subtext(poolType === "AUTO" ? "选择保底节点。启动时使用保底，仅改保底不会立即切换。" : "选择默认节点，保存后运行中的出站将立即切换。") +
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
  if (id === def) def = pool[0] || null
  drawPool()
}
