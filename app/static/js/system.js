import { api, redirectLogin, useRevision } from "./api.js"
import {
  $,
  esc,
  btn,
  tag,
  title,
  table,
  date,
  time,
  actions,
  modal,
  toast,
  tabs,
  field,
  hint,
  fields,
  options,
  empty,
  error,
} from "./ui.js"

const kinds = {
  system: "系统",
  instance: "实例",
  subscription: "订阅",
  health: "检测",
  validation: "校验",
  switch: "切换",
  connections: "断连",
  core: "内核",
}
export async function logs() {
  if (!$("#records")) {
    $("#page").innerHTML =
      `<section class="panel">${title("事件日志", 0, btn("download", "下载日志", "", "", "download"))}
      <div class="filters"><input type="search" placeholder="搜索事件或 ID"><select>${options([["", "全部类型"], ...Object.entries(kinds)])}</select></div><div id="records"></div></section>`
    $(".filters").oninput = () => drawLogs().catch(error)
  }
  await drawLogs()
}
let search = 0
let displayed = []
actions.older = (before) => drawLogs(before)
async function drawLogs(before) {
  const seq = ++search
  const q = $(".filters input").value,
    type = $(".filters select").value
  const data = await api(
    "/logs?" + new URLSearchParams({ q, type, ...(before ? { before_id: before } : {}) }),
  )
  if (seq !== search) return
  displayed = before ? [...displayed, ...data.items] : data.items
  $("h2 em").textContent = data.total
  $("#records").innerHTML = data.total
    ? table(
        ["发生时间", "类型", "事件内容"],
        displayed.map((l) => [
          date(l.time).slice(0, 5) + " " + time(l.time),
          tag(kinds[l.type], l.failed ? "bad" : ""),
          `<span class="${l.failed ? "bad" : ""}">${esc(l.message)}</span>`,
        ]),
      )
    : empty(q || type ? "无匹配结果" : "暂无数据")
  if (data.next_before_id)
    $("#records").insertAdjacentHTML("beforeend", btn("older", "加载更多", data.next_before_id))
}
actions.download = async () => {
  const a = document.createElement("a")
  a.href = URL.createObjectURL(await api("/logs/download"))
  a.download = "proxyhub.log"
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

const categories = { settings: "全局设置", health: "健康检测", core: "内核管理", account: "账号管理" }
const params = [
  ["timeout", "超时（秒）", 1, 30],
  ["expected_status", "期望 HTTP 状态码", 100, 599],
  ["current_interval", "当前节点间隔（秒）", 10, 3600],
  ["standby_interval", "备用节点间隔（秒）", 10, 3600],
  ["ungrouped_interval", "未编组间隔（秒）", 10, 3600],
  ["failure_threshold", "连续失败次数", 1, 10],
  ["max_concurrency", "最大并发数", 1],
]
export async function settings() {
  const data = useRevision(await api("/settings"))
  const s = data.health,
    hash = location.hash.slice(1)
  const key = Object.hasOwn(categories, hash) ? hash : "settings"
  const body = {
    settings: `<dl><dt>管理服务</dt><dd>在线</dd><dt>Web 监听</dt><dd>${esc(data.web.host)}:${data.web.port}</dd><dt>进程守护间隔</dt><dd>${data.supervisor_interval} 秒</dd><dt>AUTO 判断周期</dt><dd>${data.auto_interval} 秒（固定）</dd></dl>${hint("Web 监听地址仅通过配置文件修改，重启管理服务后生效。")}`,
    health: `<form id="health">${field("url", "检测地址", s.url, "url")}<div class="pair">${params.map(([k, text, min, max]) => field(k, text, s[k], "number", `required min="${min}" ${max ? "max=" + max : ""}`)).join("")}</div>
      ${hint("全局生效。修改地址、状态码或超时将清空已有结果和 AUTO 计数。")}
      <div id="formError" role="alert"></div><div class="actions"><button class="primary">保存设置</button>${btn("defaults", "填入默认值")}</div></form>`,
    core: `<dl><dt>共用内核</dt><dd>Mihomo</dd><dt>当前版本</dt><dd>${esc(data.core.version || "未安装")}</dd><dt>可降级版本</dt><dd>${esc(data.core.previous_version || "无")}</dd></dl>
      ${hint("请在停止应用后，将已核验的可执行文件放入数据目录 bin/mihomo，再启动应用。")}`,
    account: `<dl><dt>管理员</dt><dd>${esc(data.username)}</dd></dl><div class="actions">${btn("account", "修改账号", "", "primary")}${btn("logout", "退出登录")}</div>`,
  }
  $("#page").innerHTML =
    tabs(categories, key) + `<section class="panel narrow">${title(categories[key])}${body[key]}</section>`
  actions.account = () =>
    modal(
      "修改账号",
      field("username", "用户名", data.username) +
        field("current_password", "当前密码", "", "password") +
        field("new_password", "新密码", "", "password") +
        field("confirm_password", "确认密码", "", "password"),
      "保存并退出",
      async (f) => {
        if (f.new_password !== f.confirm_password) throw Error("两次密码不一致")
        await api("/account", "PUT", f)
        redirectLogin()
        return false
      },
    )
  actions.defaults = () => {
    for (const [k, v] of Object.entries(data.defaults)) $("#health").elements[k].value = v
  }
  if (key === "health")
    $("#health").onsubmit = async (e) => {
      e.preventDefault()
      const f = fields(e.target)
      for (const [k] of params) f[k] = Number(f[k])
      e.target.inert = true
      try {
        await api("/settings/health", "PUT", f)
        await settings()
        toast("检测设置已保存")
      } catch (err) {
        e.target.inert = false
        $("#formError").textContent = err.message
      }
    }
}
