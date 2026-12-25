export const mobile = matchMedia("(max-width: 900px)")
import { persist, state, source } from "./api.js"
export const $ = (s, root = document) => root.querySelector(s)
export const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  )
export const icon = (id) => `<svg aria-hidden="true"><use href="icons/ui.svg#${id}"/></svg>`
export const btn = (action, title, id = "", cls = "", ic = "") =>
  `<button type="button" class="${cls}" data-act="${action}" data-id="${esc(id)}">${ic ? icon(ic) : ""}${title}</button>`
export const add = (act, title) => btn(act, title, "", "primary", "plus")
export const tag = (s, tone = "") => `<span class="tag ${tone}">${esc(s)}</span>`
export const status = (o) =>
  tag(
    state(o),
    state(o) === "运行中" ? "ok" : ["转发阻断", "启动失败", "未知"].includes(state(o)) ? "bad" : "",
  )
export const date = (t) => (t ? new Date(t).toLocaleString("sv-SE").slice(5, 16) : "—")
export const time = (t) => new Date(t).toTimeString().slice(0, 8)
export const subtext = (s) => `<small>${s}</small>`
export const title = (name, count = "", actions = "") =>
  `<div class="line"><h2>${name} ${count !== "" ? `<em>${count}</em>` : ""}</h2><div class="actions">${actions}</div></div>`
export const empty = (text = "暂无数据") => `<div class="empty">${icon("box")}${text}</div>`
export const table = (heads, rows) =>
  rows.length
    ? `<div class="table"><table><thead><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows
        .map((row) => `<tr>${row.map((v, i) => `<td data-label="${esc(heads[i])}">${v}</td>`).join("")}</tr>`)
        .join("")}</tbody></table></div>`
    : empty()
export const options = (items, val) =>
  items
    .map((x) => {
      const [id, name] = Array.isArray(x) ? x : [x, x]
      return `<option value="${esc(id)}" ${String(id) === String(val) ? "selected" : ""}>${esc(name)}</option>`
    })
    .join("")
export const field = (name, text, val = "", type = "text", attrs = "required") =>
  `<label>${text}<input name="${name}" type="${type}" value="${esc(val)}" ${attrs}></label>`
export const pick = (name, text, items, val) =>
  `<label>${text}<select name="${name}">${options(items, val)}</select></label>`
export const hint = (s) => `<p class="hint">${s}</p>`
export const nodeTitle = (n) => esc(n.name) + subtext(esc(source(n)) + " · #" + n.id)
export const actions = {}
export const dialog = $("dialog")
export function fields(form) {
  return Object.fromEntries(new FormData(form))
}
export function refresh() {
  persist()
  window.dispatchEvent(new Event("render"))
}
let timer
export function toast(msg) {
  const el = $("#toast")
  el.textContent = msg
  el.hidden = false
  clearTimeout(timer)
  timer = setTimeout(() => (el.hidden = true), 4200)
}
export function error(e) {
  if (dialog.open) $("#error").textContent = e.message
  else toast(e.message)
}
export function modal(name, body, submit, callback, wide = false) {
  dialog.className = wide ? "wide" : ""
  dialog.innerHTML = `<form autocomplete="off"><header class="line"><h2 id="title">${esc(name)}</h2><button aria-label="关闭" type="button" data-act="close">×</button></header>
    <div class="body">${body}</div>
    <footer><div id="error" role="alert"></div><div class="actions">${btn("close", submit ? "取消" : "关闭")}${submit ? `<button class="${submit === "删除" ? "danger" : "primary"}">${submit}</button>` : ""}</div></footer></form>`
  if (!dialog.open) dialog.showModal()
  const form = $("form", dialog)
  form.onsubmit = async (e) => {
    e.preventDefault()
    try {
      if (form.dataset.progress) {
        if (form.inert) return
        form.inert = true
        $("#title").textContent = form.dataset.progress
        await new Promise((resolve) => setTimeout(resolve, 550))
        if (!dialog.open || !form.isConnected) return
        form.inert = false
      }
      const msg = callback(fields(form), form)
      if (msg === false) return
      dialog.close()
      refresh()
      toast(msg || "已保存")
    } catch (err) {
      error(err)
    }
  }
  return form
}
dialog.onclose = () => {
  if (!dialog.open) dialog.replaceChildren()
}
actions.close = () => dialog.close()
export const confirmAction = (name, msg, fn, submit = "确认") => modal(name, `<p>${esc(msg)}</p>`, submit, fn)
export function del(item, fn) {
  confirmAction(
    "确认删除",
    `删除「${item.name}」？已有引用时将保留配置。`,
    () => {
      fn()
      return "已删除"
    },
    "删除",
  )
}
export function https(url) {
  try {
    const u = new URL(url)
    if (u.protocol === "https:") return u.hostname
  } catch {}
  throw Error("请输入有效的 HTTPS 地址")
}
export const tabs = (items, current) =>
  `<div class="tabs">${Object.entries(items)
    .map(([k, v]) => `<a class="${k === current ? "active" : ""}" href="#${k}">${v}</a>`)
    .join("")}</div>`
