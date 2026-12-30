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
  error,
  esc,
  field,
  hint,
  modal,
  pick,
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
function remaining({ upload, download, total }) {
  const left = [upload, download, total].some((n) => n == null)
    ? null
    : Math.max(0, total - upload - download)
  const amount = bytes(left)
  const limit = bytes(total)
  const [value, unit] = amount.split(" ")
  const display = unit && limit.endsWith(" " + unit) ? value : amount
  const text = `<strong>${display}</strong> / ${limit}`
  if (left == null || !total) return text
  const ratio = left / total
  const tone = ratio < 0.1 ? "bad" : ratio <= 0.2 ? "warn" : "ok"
  return text + `<progress aria-label="剩余流量" class="${tone}" value="${left}" max="${total}"></progress>`
}

// Use local calendar dates on a UTC scale so DST cannot change the day count.
function calendarDay(d) {
  return Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())
}

export function resetHint({ reset_cycle_months: cycle, expire }, now = new Date()) {
  if (!cycle) return ""
  const end = new Date(expire)
  if (!expire || !Number.isFinite(end.getTime())) return subtext("重置时间未知")
  if (end <= now) return ""

  const year = end.getFullYear()
  const month = end.getMonth()
  const gap = (year - now.getFullYear()) * 12 + month - now.getMonth()
  const today = calendarDay(now)
  // Only the first candidate can fall earlier in the current month.
  for (let k = Math.floor(gap / cycle); k > 0; k--) {
    const target = month - k * cycle
    const last = new Date(Date.UTC(year, target + 1, 0)).getUTCDate()
    const reset = Date.UTC(year, target, Math.min(end.getDate(), last))
    if (reset < today) continue
    const days = (reset - today) / 86400000
    if (!days) return subtext("今日重置")
    const dateLabel = new Date(reset).toISOString().slice(5, 10).replace("-", "/")
    return subtext(`${days === 1 ? "明天" : days + " 天后"}重置 · ${dateLabel}`)
  }
  return subtext("到期前无重置")
}

function countdown(expire) {
  if (!expire) return tag("到期未知")
  const hours = (Date.parse(expire) - Date.now()) / 3600000
  let label
  if (hours <= 0) label = tag("已过期", "bad")
  else if (hours < 1) label = tag("即将到期", "bad")
  else if (hours < 24) label = tag(`还有 ${Math.floor(hours)} 小时`, "bad")
  else label = tag(`还有 ${Math.floor(hours / 24)} 天`, hours <= 120 ? "warn" : "ok")
  return label + subtext(date(expire).slice(0, 5) + " 到期")
}

let batch = null
export function subscriptionOverview(list) {
  if (!list.length) return ""
  const action = batch
    ? `<button class="primary" disabled>${batch}</button>`
    : btn("refreshAll", "刷新全部", "", "primary", "refresh")
  const rows = list.map((s) => {
    const last = s.refreshed_at ? date(s.refreshed_at).replace(" ", "<wbr> ") : "未刷新"
    let result = last
    if (s.busy) result = tag("更新中") + subtext(last)
    else if (s.refresh_error) {
      result = btn("refreshSub", '刷新失败 <span aria-label="重试">↻</span>', s.id, "link bad") + subtext(last)
    }
    return [
      `<b class="source-name" tabindex="0" title="${esc(s.name)}">${esc(s.name)}</b>`,
      remaining(s) + resetHint(s),
      countdown(s.expire),
      result,
    ]
  })
  return `<section class="panel overview sub-overview">
    ${title("订阅概览", list.length, action)}
    ${table(["订阅名称", "剩余流量", "距离到期", "最近刷新"], rows)}</section>`
}

actions.refreshAll = async (_, button) => {
  if (batch) return
  batch = "刷新中…"
  button.disabled = true
  button.textContent = batch
  try {
    const job = await api("/subscriptions/refresh-all", "POST")
    let completed = -1
    const result = await waitTask(job.task_id, (task) => {
      if (task.result || completed === task.completed) return
      completed = task.completed
      batch = `刷新中 ${completed}/${task.total}`
      network().catch(error)
    })
    toast(result.message)
  } finally {
    batch = null
    const current = $(".sub-overview button.primary")
    if (current) {
      current.disabled = false
      current.dataset.act = "refreshAll"
      current.textContent = "刷新全部"
    }
    await network()
  }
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
    usage(s) + resetHint(s),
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

actions.subscription = async (id) => {
  const s = id ? await api(path(id)) : null
  if (dialog.open) return
  if (id && typeof s.note !== "string") throw Error("无法读取订阅备注，请检查服务版本")
  const keywords = (name, text) =>
    `<label>${text}<textarea name="${name}" rows="2" placeholder="逗号或换行分隔">${esc(s?.[name])}</textarea></label>`
  const form = modal(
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
      pick(
        "reset_cycle_months",
        "流量重置周期",
        [["", "未设置"], ...[1, 3, 6, 12].map((n) => [n, n + " 个月"])],
        s?.reset_cycle_months ?? "",
      ) +
      hint("按订阅到期日推算重置日期。") +
      keywords("include", "包含关键词") +
      keywords("exclude", "排除关键词") +
      (id ? '<label>备注（选填）<textarea name="note" rows="4" maxlength="500" placeholder="最多 500 字，请勿填写密码或密钥"></textarea></label>' : "") +
      hint("仅保存配置，地址和过滤条件在下一次同步时应用到节点。"),
    "保存",
    async (body) => {
      body.reset_cycle_months = body.reset_cycle_months ? Number(body.reset_cycle_months) : null
      await api(id ? path(id) : "/subscriptions", id ? "PATCH" : "POST", body)
      return "已保存，周期立即生效，地址和过滤条件下次同步时生效"
    },
  )
  if (id) form.elements.note.value = s.note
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
