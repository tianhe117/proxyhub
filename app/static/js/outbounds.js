import { api, label } from "./api.js"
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
  return `<section class="compact-output ${auto(o) ? "" : "manual-pool"}"><div class="output-head">
    <button type="button" class="plain group-toggle" id="outbound-${o.id}" data-act="toggleOutput" data-id="${o.id}" aria-expanded="${open(o.id)}">
      <span><strong>${esc(o.name)}</strong>${tag(o.type, auto(o) ? "auto" : "manual")}
      <small>${n ? esc(n.name) : "—"} · ${o.members.length} 个节点</small></span>
    </button><div>${status(o)}${n ? health(n) : ""}</div></div>
    ${open(o.id) ? expandedPool(o) : ""}</section>`
}
function expandedPool(o) {
  const info = mobile.matches
    ? ""
    : `<div class="line"><div>关联入站 · ${names(o)}</div>${direct(o) ? "" : btn("outputConfig", "名称与类型", o.id, "link")}</div>`
  const issue = [o.reason, o.switch_warning, o.all_failed && "全组不可用，仍保留原路由。"].filter(Boolean).join(" · ")
  if (direct(o)) return info + subtext("全局唯一直连出站，无需节点池。")
  if (!o.members.length)
    return info + subtext(mobile.matches ? "节点池为空" : "节点池为空，点击编辑添加成员。")
  return (
    info +
    (issue ? hint(esc(issue)) : "") +
    (auto(o)
      ? subtext((mobile.matches ? "" : "普通节点按顺序优先使用，保底节点不参与排序选路。") +
          `连续失败 ${o.failure_count} / ${o.failure_threshold}`)
      : mobile.matches ? "" : subtext("排序仅改变显示顺序，切换节点会同时更新默认选择。")) +
    table(
      ["顺序", "节点 / 来源", "检测结果", "用途", "操作"],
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
        return [
          index + 1,
          nodeTitle(n),
          health(n),
          badges || (mobile.matches ? "" : "—"),
          `<div class="actions">${move}${choose}</div>`,
        ]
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
actions.outputConfig = (id) => {
  const o = out(id)
  const form = modal(
    "名称与类型",
    field("name", "名称", o.name) + pick("type", "类型", types(), o.type) + hint("关联入站 · " + names(o)),
    "保存",
    async (f) => {
      const result = await api("/outbounds/" + id, "PATCH", f)
      return result.message
    },
  )
  const type = form.elements.type
  type.onchange = () => showImpact(form, "PATCH", "/outbounds/" + id, { type: type.value })
  type.onchange()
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
async function choose(path, body) {
  const scope = await impact("PUT", path, body)
  const action = scope.affected.running ? "切换" : "设为默认"
  confirmAction(
    "切换默认节点",
    label(scope.affected.target) + " · " + node(scope.affected.target.id).source_name + "。" + scope.message,
    async () => {
      const result = await api(path, "PUT", body, scope.confirmation)
      if (result.status !== "success") return result.message || result.errors.map((e) => e.message).join("、")
      return "默认节点已更新"
    },
    action,
  )
  return false
}
actions.switch = (key) => {
  const [id, node_id] = key.split("-").map(Number)
  return choose("/outbounds/" + id + "/selection", { node_id })
}

let pool, def, poolType
actions.output = (id) => {
  const o = out(id)
  poolType = o?.type || "MANUAL"
  pool = [...(o?.node_ids || [])]
  def = o?.default_node_id
  const path = id ? "/outbounds/" + id + "/members" : "/outbounds"
  const form = modal(
    o ? "编辑出站 · " + o.name : "新建出站",
    `${o ? hint("成员变化将重启运行中的 Gateway。关联入站 · " + names(o)) : field("name", "名称") + pick("type", "类型", types())}
    <div id="pool"></div><h3>添加成员</h3>
    <div class="filters"><input type="search" id="match" placeholder="搜索节点名称"><select id="origin" aria-label="筛选来源">${options(
      [["", "全部来源"], ["self", "自建"], ...data.subscriptions.map((s) => [s.id, label(s)])],
    )}</select></div>
    <div id="available"></div>`,
    "保存",
    async (f) => {
      const body = { node_ids: pool, default_node_id: def || null }
      if (o) {
        if (
          !auto(o) && o.running &&
          def !== o.default_node_id &&
          pool.length === o.node_ids.length &&
          pool.every((k) => o.node_ids.includes(k))
        ) {
          return choose(path, body)
        }
        await api(path, "PUT", body)
      } else await api(path, "POST", { ...body, name: f.name, type: f.type })
    },
    true,
  )
  if (o) showImpact(form, "PUT", path, { node_ids: pool, default_node_id: def })
  else form.elements.type.onchange = (e) => {
    poolType = e.target.value
    drawPool()
  }
  $("#match").oninput = available
  $("#origin").onchange = available
  drawPool()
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
