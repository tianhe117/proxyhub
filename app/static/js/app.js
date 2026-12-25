import { network } from "./network.js"
import { api, page, redirectLogin } from "./api.js"
import { $, actions, dialog, error, fields, mobile, toast } from "./ui.js"
import { logs, settings } from "./system.js"

const phonePages = ["dashboard", "outbounds", "logs", "settings"]
const renderers = {
  logs,
  settings,
  nodes: network,
  dashboard: network,
  inbounds: network,
  routes: network,
  outbounds: network,
}
async function render() {
  if (mobile.matches && !phonePages.includes(page)) return location.replace("/outbounds")
  try {
    if (renderers[page]) await renderers[page]()
    else $("#page").textContent = "订阅管理尚未开放。可在节点页添加自建节点。"
  } catch (err) {
    if (!$("#page").childElementCount) $("#page").textContent = "加载失败，请刷新重试"
    error(err)
  }
}
actions.reload = render
actions.logout = async () => {
  await api("/logout", "POST")
  redirectLogin()
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]")
  if (!b || b.disabled || b.dataset.busy) return
  b.dataset.busy = "1"
  try {
    await actions[b.dataset.act](Number(b.dataset.id) || b.dataset.id, b)
  } catch (err) {
    error(err)
  } finally {
    delete b.dataset.busy
  }
})
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload()
})
if (page === "login") {
  $("form").onsubmit = async (e) => {
    e.preventDefault()
    const submit = $("button")
    submit.disabled = true
    try {
      await api("/login", "POST", fields(e.target))
      location.replace("/dashboard")
    } catch (err) {
      $("#error").textContent = err.message
      submit.disabled = false
    }
  }
} else {
  window.addEventListener("hashchange", () => {
    dialog.close()
    render()
  })
  mobile.addEventListener("change", () => {
    if (!["settings", "logs"].includes(page)) {
      dialog.close()
      render()
    }
  })
  window.addEventListener("refresh", render)
  api("/session")
    .then(render)
    .catch((err) => toast(err.message))
}
