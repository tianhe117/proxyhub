import { api, label } from "./api.js"
import { data, network, waitTask } from "./network.js"
import {
  $,
  actions,
  add,
  btn,
  date,
  del,
  dialog,
  esc,
  field,
  hint,
  modal,
  subtext,
  table,
  tag,
  title,
  toast,
} from "./ui.js"

const find = (id) => data.subscriptions.find((s) => s.id === id)
const path = (id) => "/subscriptions/" + id
const expiry = {
  unknown: ["到期未知"],
  valid: ["有效", "ok"],
  soon: ["即将到期", "warn"],
  expired: ["已过期", "bad"],
}
function bytes(value) {
  if (value == null) return "未知"
  let i = 0
  while (value >= 1024 && i < 5) {
    value /= 1024
    i++
  }
  return +value.toFixed(2) + " " + ["B", "KB", "MB", "GB", "TB", "PB"][i]
}
function usage({ upload, download, total }) {
  const used = upload == null || download == null ? null : upload + download
  const bar =
    total && used != null
      ? `<progress aria-label="流量用量" value="${Math.min(used, total)}" max="${total}"></progress>`
      : ""
  return (
    bytes(used) + " / " + bytes(total) + bar + subtext("上传 " + bytes(upload) + "　下载 " + bytes(download))
  )
}
function row(s) {
  const error = [s.sync_error, s.refresh_error].filter(Boolean)
  return [
    esc(s.name) +
      subtext("#" + s.id + " · " + esc(s.domain)) +
      (s.provider === "failed" ? tag("Provider 异常", "bad") : ""),
    s.node_count,
    usage(s),
    tag(...expiry[s.expiry_state]) + (s.expire ? subtext(date(s.expire).slice(0, 5) + " 到期") : ""),
    (s.synced_at ? "同步 " + date(s.synced_at) : "未同步") +
      subtext("刷新 " + date(s.refreshed_at)) +
      error.map((msg) => `<small class="bad">${esc(msg)}</small>`).join(""),
    `<div class="actions">${s.busy ? tag("更新中") : btn("sync", "同步", s.id, "link") + btn("refreshSub", "刷新", s.id, "link")}${btn("subscription", "编辑", s.id, "link")}${btn("deleteSub", "删除", s.id, "plain bad")}</div>`,
  ]
}
export function subscriptions() {
  const list = data.subscriptions
  $("#page").innerHTML = `<section class="panel subscriptions">
    ${title("订阅来源", list.length, add("subscription", "添加订阅"))}
    ${table(["订阅名称", "节点", "已用流量 / 总量", "有效期", "最近更新", "操作"], list.map(row))}
    ${hint("刷新仅更新流量与到期时间。同步会直接应用节点变化，移除失效成员，可能中断相关连接。")}
    </section>`
}

actions.subscription = (id) => {
  const s = find(id)
  const keywords = (name, text) =>
    `<label>${text}<textarea name="${name}" rows="2" placeholder="逗号或换行分隔">${esc(s?.[name])}</textarea></label>`
  modal(
    id ? "编辑订阅" : "添加订阅",
    field("name", "订阅名称", s?.name) +
      field(
        "url",
        "HTTPS 地址",
        "",
        "password",
        id
          ? 'placeholder="留空保留原地址" autocomplete="new-password"'
          : 'required placeholder="请输入 HTTPS 地址" autocomplete="new-password"',
      ) +
      keywords("include", "包含关键词") +
      keywords("exclude", "排除关键词") +
      hint("仅保存配置，地址和过滤条件在下一次同步时应用到节点。"),
    "保存",
    async (body) => {
      await api(id ? path(id) : "/subscriptions", id ? "PATCH" : "POST", body)
      return "已保存，下次同步时生效"
    },
  )
}
actions.deleteSub = (id) => del(find(id), () => api(path(id), "DELETE"))

function report(r, source) {
  if (r.status !== "success")
    return (
      `<p class="bad">${esc(r.message)}</p>` +
      (r.preserved ? hint("保留上次成功的原文、节点和出站引用。") : "")
    )
  const lines = [`同步完成 · 新增 ${r.added}，修改 ${r.updated}，删除 ${r.removed}，跳过 ${r.skipped}`]
  if (r.changed.includes(-source.id)) lines.push(source.node_count ? "已重新应用来源配置" : "已启动 Provider")
  for (const x of r.skipped_items) lines.push(`第 ${x.position} 项 · ${x.name || "无有效名称"} · ${x.reason}`)
  for (const o of r.affected) {
    const effect = r.empty_outbound_ids.includes(o.id)
      ? " · 空池，保留绑定"
      : r.changed.includes(o.id)
        ? " · Gateway 已重启"
        : ""
    lines.push("影响 " + label(o) + effect)
  }
  return lines.map((line) => `<p>${esc(line)}</p>`).join("")
}
async function update(id, op) {
  const source = find(id)
  const task = await api(path(id) + "/" + op, "POST")
  toast(op === "sync" ? "正在同步…" : "正在刷新…")
  const r = await waitTask(task.task_id)
  do {
    if (dialog.open) await new Promise((resolve) => dialog.addEventListener("close", resolve, { once: true }))
    await network()
  } while (dialog.open)
  if (op === "sync") {
    $("#toast").hidden = true
    modal("同步结果 · " + label(source), report(r, source))
  } else toast(r.status === "success" ? "已刷新流量和到期时间" : r.message + "，保留上次成功记录")
}
actions.sync = (id) => update(id, "sync")
actions.refreshSub = (id) => update(id, "refresh")
