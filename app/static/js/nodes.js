import { api, label, page } from "./api.js"
import { data, network, waitTask, pressed } from "./network.js"
import {
  $,
  esc,
  btn,
  add,
  tag,
  title,
  table,
  empty,
  actions,
  modal,
  hint,
  toast,
  subtext,
  date,
  options,
  dialog,
} from "./ui.js"

const node = (id) => data.nodes.find((n) => n.id === id)
const resultName = { success: "成功", unknown: "未知", failed: "失败" }
const active = new Map()
const pending = (id) => Array.from(active.values()).some((set) => set.has(id))
export function health(n) {
  if (!n) return "—"
  if (pending(n.id)) return tag("检测中", "auto")
  const r = n.health
  return tag(
    r.state === "success" ? r.latency_ms + " ms" : resultName[r.state],
    r.state === "success" ? "ok" : r.state === "failed" ? "bad" : "",
  )
}
export const nodeTitle = (n) => esc(n.name) + subtext(esc(n.source_name) + " · #" + n.id)

export function nodes() {
  const previous = ["query", "src", "proto", "healthFilter"].map((id) => $("#" + id)?.value || "")
  const focus = document.activeElement.id
  $("#page").innerHTML =
    `<section class="panel">${title("全部节点", data.nodes.length, btn("foldAll", "全部折叠") + btn("testAll", "检测全部", "", "", "activity") + add("custom", "自建节点"))}
    <div class="filters"><input id="query" placeholder="搜索节点名称或 ID" type="search">
    <select aria-label="来源" id="src">${options([["", "全部来源"], ...sources()])}</select>
    <select aria-label="协议" id="proto">${options([["", "全部协议"], ...new Set(data.nodes.map((n) => n.protocol.toUpperCase()))])}</select>
    <select aria-label="健康状态" id="healthFilter">${options([["", "全部状态"], ...Object.entries(resultName)])}</select>
    </div><div id="nodeList"></div></section>`
  $(".filters").oninput = () => {
    temporary.clear()
    draw()
  }
  document.querySelectorAll(".filters>*").forEach((el, index) => {
    el.value = previous[index]
    if (el.selectedIndex === -1) el.selectedIndex = 0
    if (el.id === focus) el.focus({ preventScroll: true })
  })
  draw()
}
const temporary = new Map()
const sources = () => [["self", "自建"], ...data.subscriptions.map((s) => [s.id, label(s)])]
function draw() {
  const q = $("#query").value.trim().toLowerCase().replace(/^#/, "")
  const type = $("#proto").value,
    state = $("#healthFilter").value
  const filter = q || type || state || $("#src").value
  const groups = []
  for (const [id, name] of sources()) {
    if ($("#src").value && $("#src").value !== String(id)) continue
    const all = data.nodes.filter((n) => n.source_id === id)
    const rows = all.filter(
      (n) =>
        (n.name.toLowerCase().includes(q) || String(n.id) === q) &&
        (!type || n.protocol.toUpperCase() === type) &&
        (!state || n.health.state === state),
    )
    if (!rows.length && filter) continue
    const open = filter
      ? (temporary.get(String(id)) ?? true)
      : localStorage.getItem("source." + id) !== "closed"
    const count = filter ? rows.length + " / " + all.length : all.length
    const progress = all.filter((n) => pending(n.id)).length
    const summary = progress
      ? progress + " 个检测中"
      : all.filter((n) => n.health.state === "success").length + " 个健康"
    const body = rows.length
      ? table(
          ["节点名称", "协议", "检测结果", "最近检测", "操作"],
          rows.map((n) => [
            esc(n.name) + subtext("#" + n.id),
            esc(n.protocol.toUpperCase()),
            health(n) + (!n.ready ? subtext("入口异常") : ""),
            date(n.health.time),
            `<div class="actions">${btn("detail", "详情", n.id, "link")}${btn("probe", "检测", n.id, "link")}${id === "self" ? btn("custom", "编辑", n.id, "link") + btn("removeNode", "删除", n.id, "plain bad") : ""}</div>`,
          ]),
        )
      : subtext(id === "self" ? "暂无自建节点，请添加节点" : "暂无节点，请同步订阅")
    groups.push(`<section class="node-group"><div class="line">
    <button type="button" class="plain group-toggle" data-act="fold" data-id="${id}" aria-expanded="${open}">${esc(name)} <em>${count}</em></button>
    <div class="actions">${all.length ? subtext(summary) + btn("testGroup", "检测整组", id, "link") : ""}</div></div>
    ${open ? body : ""}</section>`)
  }
  $("#nodeList").innerHTML = groups.join("") || empty("无匹配结果")
  const button = $('[data-act="foldAll"]')
  button.disabled = !groups.length
  button.textContent = $('.group-toggle[aria-expanded="true"]') ? "全部折叠" : "全部展开"
}
actions.fold = actions.foldAll = (id, button) => {
  const open = id ? button.getAttribute("aria-expanded") !== "true" : button.textContent === "全部展开"
  const filtered = Array.from(document.querySelectorAll(".filters>*")).some((el) => el.value)
  for (const b of document.querySelectorAll(".group-toggle")) {
    if (id && String(id) !== b.dataset.id) continue
    if (filtered) temporary.set(b.dataset.id, open)
    else localStorage.setItem("source." + b.dataset.id, open ? "open" : "closed")
  }
  draw()
}
actions.detail = (id) => {
  const n = node(id),
    r = n.health
  modal(
    label(n),
    `<dl><dt>来源</dt><dd>${esc(n.source_name)}${n.source_id === "self" ? "" : " #" + n.source_id + " · 订阅节点只读"}</dd><dt>协议</dt><dd>${esc(n.protocol)}</dd>
    <dt>远程地址</dt><dd>${esc(n.server)}:${esc(n.port_range || n.port)}</dd>
    <dt>健康状态</dt><dd>${health(n)} ${esc(r.reason)}</dd><dt>最近检测</dt><dd>${date(r.time)} ${r.source === "scheduled" ? "定时" : r.source ? "人工" : ""}</dd>
    <dt>关联出站</dt><dd>${esc(n.outbounds.map(label).join("、") || "无")}</dd></dl>`,
  )
}
actions.custom = async (id) => {
  const source = id ? await api("/nodes/" + id + "/yaml") : null
  if (source && source.revision !== data.revision) throw Error("配置已变化，请刷新后重选")
  const form = modal(
    id ? "编辑自建节点" : "新建自建节点",
    `<label>节点 YAML<textarea name="yaml" rows="10" required spellcheck="false" placeholder="粘贴单个 Mihomo 远程代理节点映射"></textarea></label>
    ${btn("validate", "校验 YAML")} <span id="valid"></span>${hint("保存连接参数或增删节点会重启自建 Provider，可能中断使用该来源的连接。")}`,
    "保存",
    async (f) => {
      await api(id ? "/nodes/" + id : "/nodes", id ? "PUT" : "POST", f)
      return "自建节点已保存"
    },
  )
  const area = form.elements.yaml
  area.value = source?.yaml || ""
  area.oninput = () => {
    $("#valid").textContent = ""
  }
}
actions.validate = async () => {
  const area = $("textarea", dialog),
    yaml = area.value
  $("#error").textContent = ""
  $("#valid").textContent = ""
  await api("/nodes/validate", "POST", { yaml })
  if (area.isConnected && area.value === yaml) $("#valid").textContent = "校验通过"
}
actions.removeNode = (id) =>
  modal(
    "确认删除",
    `<p>删除「${esc(label(node(id)))}」？重启自建 Provider 可能中断相关连接。</p>`,
    "删除",
    async () => {
      await api("/nodes/" + id, "DELETE")
      return "已删除"
    },
  )
actions.testAll = () => probe({ scope: "all" })
actions.testGroup = (source_id) => probe({ scope: "source", source_id })
actions.probe = (id) => probe({ scope: "nodes", node_ids: [id] })
export async function probe(body) {
  const { task_id } = await api("/checks", "POST", body)
  try {
    const result = await waitTask(task_id, (t) => {
      if (!active.has(task_id)) toast("已提交 " + t.total + " 个节点进行检测")
      active.set(
        task_id,
        new Set(t.items.filter((i) => ["queued", "running"].includes(i.status)).map((i) => i.node_id)),
      )
      for (const item of t.items) {
        const n = node(item.node_id)
        if (n && item.health) n.health = item.health
      }
      if (!dialog.open && !pressed) {
        if (page === "nodes") draw()
        else window.dispatchEvent(new Event("checks"))
      }
    })
    if (result.status !== "success")
      toast(
        result.message ||
          "检测异常 · " +
            result.errors.map((e) => "#" + e.node_id + " " + (e.health?.reason || e.message)).join("、"),
      )
    else toast("检测完成 · " + result.total + " 个节点")
  } finally {
    active.delete(task_id)
    await network()
  }
}
