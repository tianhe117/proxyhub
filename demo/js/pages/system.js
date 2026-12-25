import {
  db,
  out,
  node,
  state,
  running,
  ready,
  service,
  version,
  settings as updateSettings,
  defaults,
} from "../api.js"
import {
  $,
  mobile,
  esc,
  btn,
  tag,
  title,
  table,
  date,
  time,
  actions,
  confirmAction,
  refresh,
  toast,
  tabs,
  field,
  hint,
  fields,
  https,
  options,
} from "../ui.js"

import { routeOverview } from "./network.js"

export function dashboard() {
  const active = db.outs.filter(running)
  const listened = db.ins.filter((i) => running(out(i.out))).length
  const sources = [...new Set(db.nodes.map((n) => n.source))]
  const provider = sources.filter((s) => ready(db.nodes.find((n) => n.source === s))).length
  const issues = db.outs.filter((o) => ["启动失败", "未知", "转发阻断"].includes(state(o)))
  const stats = [
    ["inbounds", "入站", db.ins.length, listened + " 个监听中"],
    ["outbounds", "出站", db.outs.length, active.length + " 个运行中"],
    ["nodes", "节点", db.nodes.length, db.nodes.filter((n) => n.status === "成功").length + " 个健康"],
    ["subscriptions", "订阅", db.subs.length, db.subs.filter((s) => s.error).length + " 个同步异常"],
  ]
  const toggle = db.service ? "停止服务" : "启动服务"
  $("#page").innerHTML = `<section class="hero ${db.service ? "" : "off"}"><div>
    <div class="heroTitle"><span class="light"></span>${!db.service ? "代理服务已停止" : !db.version ? "等待安装内核" : !active.length ? "服务已开启 · 暂无监听" : issues.length ? "代理服务部分异常" : "代理服务运行中"}</div>
    <div class="metrics"><span>Mihomo ${db.version || "未安装"}</span><span>Provider <b>${provider} / ${sources.length}</b></span><span>Gateway <b>${active.length}</b></span></div></div>
    <div class="actions">${btn("service", toggle, toggle)}${btn("service", "Restart All", "Restart All")}${btn("service", "断开全部连接", "断开全部连接")}</div>
    </section>
    ${!db.version ? hint('服务开关已开启时，安装后自动启动符合条件的实例。<a href="#core">前往安装 →</a>') : ""}
    ${issues.length || provider < sources.length ? hint(mobile.matches ? "部分实例异常，可通过 Restart All 尝试恢复。" : '部分实例异常，请检查 <a href="#outbounds">出站</a> 和 <a href="#subscriptions">订阅</a>，可通过 Restart All 尝试恢复。') : ""}
    ${mobile.matches ? "" : `<div class="stats">${stats.map(([key, name, num, desc]) => `<a href="#${key}" class="panel stat"><span>${name}</span><strong>${num}</strong><small>${desc}</small></a>`).join("")}</div>`}
    <section class="panel">${title("路由概览", db.ins.length, mobile.matches ? "" : '<a href="#routes">管理路由 →</a>')}
    ${routeOverview()}</section>`
}
actions.service = (action) => {
  const run = () => service(action)
  if (action === "启动服务") {
    toast(run())
    refresh()
    return
  }
  const msg =
    action === "Restart All"
      ? "重启所有 Provider 和 Gateway，现有连接会中断。完成后保留当前服务开关。"
      : action === "停止服务"
        ? "关闭全部用户入站，保留管理服务、订阅同步和节点检测。"
        : "清理全部运行中 Gateway 的连接，保留监听和当前出口。客户端可重新连接。"
  confirmAction(action, msg, run).dataset.progress =
    action === "Restart All" ? "正在重启实例…" : "正在处理连接…"
}
export function logs() {
  $("#page").innerHTML =
    `<section class="panel">${title("事件日志", db.logs.length, btn("download", "下载日志", "", "", "download"))}
    <div class="filters"><input type="search" placeholder="搜索事件或 ID"><select>${options([["", "全部类型"], ...new Set(db.logs.map((l) => l.kind))])}</select></div><div id="records"></div></section>`
  const draw = () => {
    const query = $(".filters input").value.toLowerCase(),
      kind = $(".filters select").value
    $("#records").innerHTML = table(
      ["发生时间", "类型", "事件内容"],
      db.logs
        .filter((l) => (!kind || l.kind === kind) && l.msg.toLowerCase().includes(query))
        .map((l) => [
          date(l.time).slice(0, 5) + " " + time(l.time),
          tag(l.kind, l.tone || ""),
          `<span class="${l.tone || ""}">${esc(l.msg)}</span>`,
        ]),
    )
  }
  $(".filters").oninput = draw
  draw()
}
actions.download = () => {
  const a = document.createElement("a")
  a.href = URL.createObjectURL(
    new Blob([db.logs.map((l) => new Date(l.time).toISOString() + " [" + l.kind + "] " + l.msg).join("\n")], {
      type: "text/plain",
    }),
  )
  a.download = "proxyhub-demo.log"
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 500)
}
export const settingsTabs = {
  settings: "全局设置",
  health: "健康检测",
  core: "内核管理",
  account: "账号管理",
}
const params = [
  ["timeout", "超时（秒）", 1, 30],
  ["code", "期望 HTTP 状态码", 100, 599],
  ["active", "当前节点间隔（秒）", 10, 3600],
  ["standby", "备用节点间隔（秒）", 10, 3600],
  ["idle", "未编组间隔（秒）", 10, 3600],
  ["threshold", "连续失败次数", 1, 10],
  ["limit", "最大并发数", 1],
]
export function settings(key) {
  const s = db.settings
  const body = {
    settings: `<dl><dt>管理服务</dt><dd>在线</dd><dt>Web 监听</dt><dd>0.0.0.0:8080</dd><dt>进程守护间隔</dt><dd>15 秒</dd><dt>AUTO 判断周期</dt><dd>5 秒（固定）</dd></dl>${hint("Web 监听地址仅通过配置文件修改，重启管理服务后生效。")}<div class="actions">${btn("demo", "切换演示场景", "", "", "box")}</div>`,
    health: `<form id="health">${field("url", "检测地址", s.url, "url")}<div class="pair">${params.map(([k, text, min, max]) => field(k, text, s[k], "number", `required min="${min}" ${max ? "max=" + max : ""}`)).join("")}</div>
      ${hint("全局生效。修改地址、状态码或超时将清空已有结果和 AUTO 计数。模拟请求返回 204。")}
      <div class="actions"><button class="primary">保存设置</button>${btn("defaults", "填入默认值")}</div></form>`,
    core: `<dl><dt>共用内核</dt><dd>Mihomo</dd><dt>当前版本</dt><dd>${db.version || "未安装"}</dd><dt>可降级版本</dt><dd>${db.previous || "无"}</dd></dl>
      ${hint("Provider 和 Gateway 共用同一版本。演示环境不会下载或执行文件。")}
      <div class="actions">${db.version ? btn("version", "升级", "升级", "primary") + (db.previous ? btn("version", "降级", "降级") : "<button disabled>降级</button>") : btn("version", "安装 Mihomo", "安装", "primary")}</div>`,
    account: `<dl><dt>管理员</dt><dd>${esc(db.user)}</dd></dl><div class="actions">${btn("account", "修改账号", "", "primary")}${btn("logout", "退出登录")}</div>`,
  }
  $("#page").innerHTML =
    tabs(settingsTabs, key) +
    `<section class="panel narrow">${title(settingsTabs[key])}${body[key]}</section>`
  if (key === "health")
    $("#health").onsubmit = (e) => {
      e.preventDefault()
      const data = fields(e.target)
      try {
        https(data.url)
      } catch (err) {
        return toast(err.message)
      }
      for (const [k] of params) data[k] = Number(data[k])
      updateSettings(data)
      refresh()
      toast("检测设置已保存")
    }
}
actions.defaults = () => {
  for (const [k, v] of Object.entries(defaults)) $("#health").elements[k].value = v
}
actions.version = (act) =>
  (confirmAction(
    act + " Mihomo",
    `确认${act}${act === "降级" ? "到 " + db.previous : ""}？所有 Provider 和 Gateway 实例将按服务开关恢复，已有连接将中断。`,
    () => {
      version(act, db.previous)
      return "当前版本 " + db.version
    },
  ).dataset.progress = "正在" + act + " Mihomo…")
