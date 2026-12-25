import { db, scenes, reset, check } from "./api.js"
import {
  $,
  mobile,
  esc,
  icon,
  btn,
  actions,
  dialog,
  error,
  modal,
  pick,
  hint,
  field,
  fields,
  toast,
  refresh,
} from "./ui.js"
import { dashboard, logs, settings, settingsTabs } from "./pages/system.js"
import { subscriptions, nodes } from "./pages/sources.js"
import { inbounds, outbounds, routes } from "./pages/network.js"

const configPages = {
  subscriptions: ["订阅", "subscription", subscriptions],
  nodes: ["节点", "nodes", nodes],
  inbounds: ["入站", "input", inbounds],
  outbounds: ["出站", "output", outbounds],
  routes: ["路由", "route", routes],
}
const pages = {
  dashboard: ["仪表盘", "home", dashboard],
  ...configPages,
  logs: ["日志", "clock", logs],
  settings: ["设置", "settings", settings],
}
const brand = `<a class="brand" href="#dashboard"><img src="icons/logo.svg" alt="">ProxyHub</a>`
const password = () => sessionStorage.getItem("ph.password") || "tianhe"
function login() {
  if ($(".login")) return
  document.title = "登录 · ProxyHub"
  $("#app").innerHTML = `<div class="login"><form class="panel">${brand}<h1>登录管理台</h1>
    ${field("user", "用户名", db.user)}${field("password", "密码", "", "password")}
    <button class="primary">登录</button><div id="error" role="alert"></div>
    ${hint("本地演示 · " + (sessionStorage.getItem("ph.password") ? "请使用当前会话设置的演示密码" : "默认密码 tianhe"))}</form></div>`
  $("form").onsubmit = (e) => {
    e.preventDefault()
    const f = fields(e.target)
    if (f.user !== db.user || f.password !== password()) return ($("#error").textContent = "用户名或密码错误")
    sessionStorage.removeItem("ph.logout")
    location.hash = "dashboard"
    render()
  }
}
actions.logout = () => {
  sessionStorage.setItem("ph.logout", "1")
  location.hash = "login"
  render()
}
actions.account = () => {
  modal(
    "修改账号",
    field("user", "用户名", db.user) +
      field("current", "当前密码", "", "password") +
      field("next", "新密码", "", "password") +
      field("again", "确认密码", "", "password") +
      hint("仅用于演示，请勿输入真实凭据。新密码仅当前标签页有效，关闭后恢复默认密码。"),
    "保存并退出",
    (f) => {
      check(f.current === password(), "当前密码不正确")
      check(f.next === f.again, "两次密码不一致")
      check(f.user.trim(), "请输入用户名")
      db.user = f.user.trim()
      sessionStorage.setItem("ph.password", f.next)
      actions.logout()
      return "账号已更新，请重新登录"
    },
  )
}
actions.demo = () =>
  modal(
    "演示数据",
    pick("scene", "选择场景", Object.entries(scenes), db.scene) +
      hint("将重置当前浏览器内的演示配置、账号与日志。所有操作均在本地模拟，请勿填写真实密钥或订阅地址。"),
    "载入并重置",
    (f) => {
      reset(f.scene)
      location.hash = "dashboard"
      return "已载入" + scenes[f.scene]
    },
  )
actions.reload = () => {
  refresh()
  toast("已刷新本地状态")
}
const route = () => location.hash.slice(1) || "dashboard"
const phonePages = {
  dashboard: pages.dashboard,
  outbounds: pages.outbounds,
  logs: pages.logs,
  settings: pages.settings,
}
mobile.addEventListener("change", () => {
  if ($("#page") && !["settings", "logs"].includes($("#page").dataset.current)) {
    dialog.close()
    render()
  } else if ($("#page")) {
    navigation($("#page").dataset.current)
  }
})
function navigation(current) {
  const items = mobile.matches ? phonePages : pages
  $("nav").innerHTML = Object.entries(items)
    .map(
      ([key, [name, ic]]) =>
        `<a href="#${key}" ${key === current ? 'class="active" aria-current="page"' : ""}>${icon(ic)}${name}</a>`,
    )
    .join("")
  $("h1").textContent = items[current][0]
}

function render() {
  if (route() === "login" || sessionStorage.getItem("ph.logout")) return login()
  const current =
    mobile.matches && Object.hasOwn(configPages, route())
      ? "outbounds"
      : Object.hasOwn(settingsTabs, route())
        ? "settings"
        : Object.hasOwn(pages, route())
          ? route()
          : "dashboard"
  const [name, , page] = (mobile.matches ? phonePages : pages)[current]
  document.title = name + " · ProxyHub"
  $("#app").innerHTML = `<aside>${brand}<nav aria-label="主导航"></nav>
    <div class="sidefoot">${btn("demo", "演示数据", "", "", "box")}<div class="user"><a href="#account">${icon("user")}${esc(db.user)}</a>${btn("logout", "退出", "", "plain", "exit")}</div></div>
    </aside><main><div class="line top"><h1></h1><div class="actions">
    ${btn("demo", "本地演示", "", "demo", "box")}${btn("reload", "刷新", "", "", "refresh")}</div></div>
    <div id="page" data-current="${current}"></div></main>`
  navigation(current)
  page(route())
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-act]")
  if (!b || b.disabled) return
  try {
    actions[b.dataset.act](Number(b.dataset.id) || b.dataset.id, b)
  } catch (err) {
    error(err)
  }
})
window.addEventListener("hashchange", () => {
  dialog.close()
  render()
  window.scrollTo(0, 0)
})
window.addEventListener("render", render)
window.addEventListener("runtime", () => {
  if (
    !dialog.open &&
    $("#page") &&
    !["nodes", "logs", "settings"].includes($("#page").dataset.current) &&
    !window.getSelection().toString()
  )
    render()
})
render()
