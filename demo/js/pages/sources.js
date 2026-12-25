import {
  db,
  persist,
  node,
  sub,
  members,
  refs,
  source,
  label,
  ready,
  check,
  save,
  remove,
  saveNode,
  sync,
  test,
  testing,
  simulate,
} from "../api.js"
import {
  $,
  esc,
  btn,
  add,
  tag,
  subtext,
  title,
  table,
  empty,
  date,
  actions,
  modal,
  del,
  refresh,
  toast,
  field,
  hint,
  https,
  options,
  dialog,
} from "../ui.js"

const mobileSubscriptions = matchMedia("(max-width: 900px)")
mobileSubscriptions.addEventListener("change", () => {
  if (location.hash === "#subscriptions" && $("#page")) subscriptions()
})

export function subscriptions() {
  const mobile = mobileSubscriptions.matches
  const heading = title("订阅来源", db.subs.length, add("subscription", "添加订阅"))
  const note = hint("刷新仅更新流量与到期时间。同步会直接应用节点变化，可能中断关联连接。")
  const rows = db.subs.map((s) => {
    const days = Math.ceil((s.expiry - Date.now()) / 86400000)
    const validity = !s.expiry
      ? tag("未同步")
      : days <= 0
        ? tag("已过期", "bad")
        : days <= 5
          ? tag("即将到期", "warn")
          : tag("有效", "ok")
    const identity = `#${s.id} · ${esc(s.domain)}`
    const count = members(s.id).length
    const used = s.up + s.down
    const quota = s.total ? used + " / " + s.total + " GB" : "流量未知"
    const expiry = s.expiry ? date(s.expiry).slice(0, 5) + " 到期" : "到期时间未知"
    const traffic = `<progress value="${used || 0}" max="${s.total || 1}"></progress>
        <small>上传 ${s.up ?? "—"} GB　下载 ${s.down ?? "—"} GB</small>`
    const error =
      s.offline || s.error ? `<p class="bad">${s.offline ? "Provider 异常" : esc(s.error)}</p>` : ""
    const controls = `<div class="actions">${btn("sync", "同步", s.id, mobile ? "primary" : "link")}${btn("metadata", "刷新", s.id, mobile ? "" : "link")}${btn("subscription", "编辑", s.id, mobile ? "" : "link")}${btn("removeSub", "删除", s.id, "plain bad")}</div>`
    if (mobile)
      return `<section class="panel">${title(esc(s.name), "", validity)}
        <small>${identity} · ${count} 个节点</small>
        <div class="line quota"><b>${quota}</b><small>${expiry}</small></div>
        ${traffic}
        <p>同步 ${date(s.sync)}　刷新 ${date(s.refresh)}</p>
        ${error}${controls}</section>`
    return [
      esc(s.name) + subtext(identity),
      count,
      quota + traffic,
      validity + subtext(expiry),
      "同步 " + date(s.sync) + subtext("刷新 " + date(s.refresh)) + error,
      controls,
    ]
  })
  const blank = empty("添加订阅后，点击同步以生成测试节点")
  $("#page").innerHTML = mobile
    ? heading + note + (rows.length ? `<div class="cards">${rows.join("")}</div>` : blank)
    : `<section class="panel subscriptions">${heading}${rows.length ? table(["订阅名称", "节点", "已用流量 / 总量", "有效期", "最近更新", "操作"], rows) : blank}${note}</section>`
}
actions.subscription = (id) => {
  const s = sub(id)
  modal(
    s ? "编辑订阅" : "添加订阅",
    field("name", "订阅名称", s?.name) +
      field(
        "url",
        "HTTPS 地址",
        "",
        "url",
        s ? 'placeholder="留空保留原地址"' : 'placeholder="https://example.org/demo" required',
      ) +
      ["include", "exclude"]
        .map(
          (k, i) =>
            `<label>${i ? "排除" : "包含"}关键词<textarea name="${k}" rows="2" placeholder="逗号或换行分隔">${esc(s?.[k])}</textarea></label>`,
        )
        .join("") +
      hint("仅保存配置，下一次同步时生效。地址不会被访问，仅保留域名。请使用虚构地址。"),
    "保存",
    (f) => {
      check(f.name.trim(), "请输入订阅名称")
      const domain = f.url ? https(f.url) : s.domain
      const data = { name: f.name.trim(), domain, include: f.include, exclude: f.exclude }
      if (!s) Object.assign(data, { size: 16, rev: 0 })
      if (s && f.url && s.expiry < Date.now()) Object.assign(data, { expiry: null, error: "" })
      save(db.subs, s, data, "订阅")
      return "已保存，点击同步更新节点"
    },
  )
}
actions.removeSub = (id) => del(sub(id), () => remove(db.subs, sub(id), "订阅"))
function fetchMock(id, full) {
  const msg = sync(sub(id), full)
  refresh()
  if (full) modal("同步结果", `<p>${esc(msg)}</p>`)
  else toast(msg)
}
actions.sync = (id) => fetchMock(id, true)
actions.metadata = (id) => fetchMock(id, false)

// Search temporarily reveals matching groups. Only explicit toggles change saved preferences.
const revealed = new Set()

function setFolded(buttons, folded) {
  const collapsed = new Set(db.collapsedGroups)
  for (const button of buttons) {
    const id = Number(button.dataset.id)
    revealed.delete(id)
    if (folded) collapsed.add(id)
    else collapsed.delete(id)
  }
  db.collapsedGroups = groups().map((g) => g.id).filter((id) => collapsed.has(id))
  persist()
  draw()
}

function groups() {
  return [{ id: 0, name: "自建节点" }, ...db.subs]
}

export function nodes() {
  revealed.clear()
  $("#page").innerHTML =
    `<section class="panel">${title("全部节点", db.nodes.length, btn("foldAll", "全部折叠") + btn("testAll", "检测全部", "", "", "activity") + add("custom", "自建节点"))}
  <div class="filters"><input id="query" placeholder="搜索节点名称或 ID" type="search">
    <select aria-label="来源" id="src">${options([["", "全部来源"], [0, "自建"], ...db.subs.map((s) => [s.id, s.name])])}</select>
    <select aria-label="协议" id="proto">${options([["", "全部协议"], ...new Set(db.nodes.map((n) => n.type))])}</select>
    <select aria-label="健康状态" id="healthFilter">${options([["", "全部状态"], "成功", "失败", "未知"])}</select>
    </div><div id="nodeList"></div></section>`
  $(".filters").oninput = () => draw(true)
  draw()
}

function nodeTable(rows) {
  return table(
    ["节点名称", "协议", "检测结果", "最近检测", "操作"],
    rows.map((n) => [
      esc(n.name) + subtext("#" + n.id),
      esc(n.type),
      health(n),
      date(n.time),
      `<div class="actions">${btn("detail", "详情", n.id, "link")}${btn("probe", "检测", n.id, "link")}${n.source ? "" : btn("custom", "编辑", n.id, "link") + btn("removeNode", "删除", n.id, "plain bad")}</div>`,
    ]),
  )
}

function draw(expandMatches = false) {
  const term = $("#query").value.trim().toLowerCase(),
    src = $("#src").value,
    type = $("#proto").value,
    status = $("#healthFilter").value
  if (expandMatches) revealed.clear()
  const listing = $("#nodeList")
  const focus = listing.contains(document.activeElement) ? document.activeElement.dataset : null
  const html = []
  for (const { id, name } of groups()) {
    if (src && Number(src) !== id) continue
    const all = members(id)
    const rows = all.filter(
      (n) =>
        (n.name.toLowerCase().includes(term) || String(n.id) === term) &&
        (!type || type === n.type) &&
        (!status || n.status === status),
    )
    if (!rows.length && (term || type || status)) continue
    if (expandMatches && (term || src || type || status)) revealed.add(id)
    const open = revealed.has(id) || !db.collapsedGroups?.includes(id)
    const count = rows.length === all.length ? all.length : rows.length + " / " + all.length
    const pending = all.filter((n) => testing(n.id)).length
    const summary = pending
      ? pending + " 个检测中"
      : all.filter((n) => ready(n) && n.status === "成功").length + " 个健康"
    html.push(`<section class="node-group">
      <div class="line">
        <button type="button" class="plain group-toggle" data-act="fold" data-id="${id}" aria-expanded="${open}" aria-controls="group-${id}">${esc(name)} <em>${count}</em></button>
        <div class="actions">${all.length ? subtext(summary) + btn("testGroup", "检测整组", id, "link") : ""}</div>
      </div>
      <div id="group-${id}" ${open ? "" : "hidden"}>${!open ? "" : rows.length ? nodeTable(rows) : subtext(id ? "暂无节点，请先同步订阅" : "暂无自建节点")}</div>
    </section>`)
  }
  listing.innerHTML = html.join("") || empty("没有匹配的节点")
  const foldAll = $('[data-act="foldAll"]')
  foldAll.disabled = !html.length
  foldAll.textContent = listing.querySelector('[aria-expanded="true"]') ? "全部折叠" : "全部展开"
  if (focus?.act)
    listing.querySelector(`[data-act="${focus.act}"][data-id="${focus.id}"]`)?.focus({ preventScroll: true })
}

actions.fold = (_, button) => setFolded([button], button.getAttribute("aria-expanded") === "true")
actions.foldAll = () => {
  const buttons = document.querySelectorAll("#nodeList .group-toggle")
  setFolded(buttons, !!$('#nodeList [aria-expanded="true"]'))
}
window.addEventListener("runtime", () => {
  if ($("#nodeList") && !dialog.open) draw()
})
dialog.addEventListener("close", () => {
  if ($("#nodeList")) draw()
})
export const health = (n) =>
  testing(n.id)
    ? tag("检测中", "auto")
    : !ready(n)
      ? tag("入口异常", "bad")
      : tag(n.ms ? n.ms + " ms" : n.status, n.ms ? "ok" : n.status === "失败" ? "bad" : "")
export function probe(list) {
  check(list.length, "暂无可检测的节点")
  test(list)
  toast("已提交 " + list.length + " 个节点进行检测")
  if ($("#nodeList")) draw()
}
actions.probe = (id) => probe([node(id)])
actions.testGroup = (id) => probe(members(Number(id)))
actions.testAll = () => probe(db.nodes)
actions.detail = (id) => {
  const n = node(id)
  modal(
    n.name + " #" + id,
    `<dl><dt>来源</dt><dd>${esc(source(n))}</dd><dt>协议</dt><dd>${esc(n.type)}</dd><dt>远程地址</dt><dd>${esc(n.host)}:${esc(n.port)}</dd>
  <dt>健康状态</dt><dd>${health(n)} ${esc(n.reason)}</dd><dt>最近检测</dt><dd>${date(n.time)} ${n.via || ""}</dd>
  <dt>关联出站</dt><dd>${esc(refs(id).map(label).join("、") || "无")}</dd></dl>
  ${n.source ? hint("订阅节点只读，参数由同步更新。") : ""}
  <div class="actions">${btn("fail", "模拟故障", id)}${btn("recover", "模拟恢复", id)}</div>${hint("模拟结果会持续用于后续检测，AUTO 每 5 秒判断一次。")}`,
  )
}
for (const key of ["fail", "recover"])
  actions[key] = (id) => {
    simulate(node(id), key === "fail")
    dialog.close()
    toast("已触发模拟检测")
  }
actions.removeNode = (id) => del(node(id), () => remove(db.nodes, node(id), "节点"))
function parse(text) {
  check(db.version, "请先在设置中安装 Mihomo")
  let value
  try {
    value = jsyaml.load(text, { schema: jsyaml.JSON_SCHEMA })
  } catch {
    throw Error("YAML 格式错误，请检查缩进、字段和文档数量")
  }
  check(value && typeof value === "object" && !Array.isArray(value), "请粘贴单个 YAML 映射")
  const { name, type, server, port } = value
  check(
    [name, type, server].every((x) => typeof x === "string" && x.trim()),
    "请填写 name、type 和 server",
  )
  check(
    /^[a-z0-9-]+$/i.test(type) &&
      !["direct", "reject", "dns", "select"].includes(type.toLowerCase()) &&
      !value["dialer-proxy"],
    "请输入独立远程代理协议",
  )
  check(Number.isInteger(port) && port >= 1 && port <= 65535, "port 必须是 1～65535 的整数")
  check(!/[\s/@?#]/.test(server), "请输入服务器域名或 IP")
  return { name, type: type.toUpperCase(), host: server, port }
}
actions.custom = (id) => {
  const n = node(id)
  const example = `name: ${JSON.stringify(n?.name || "东京自建")}\ntype: ${n?.type.toLowerCase() || "ss"}\nserver: ${n?.host || "demo.example.org"}\nport: ${n?.port || 8388}\ncipher: aes-128-gcm\npassword: demo-only`
  const form = modal(
    n ? "编辑自建节点" : "新建自建节点",
    `<label>节点 YAML<textarea name="yaml" rows="10" required spellcheck="false">${esc(example)}</textarea></label>
    ${btn("validate", "校验 YAML")} <span id="valid"></span>${hint("仅做结构模拟校验。只保留名称、协议、服务器和端口，其余参数为演示占位。编辑可能中断关联连接，请勿使用真实凭据。")}`,
    "保存",
    (f) => {
      saveNode(n, parse(f.yaml))
    },
  )
  form.elements.yaml.oninput = () => {
    $("#valid").textContent = ""
  }
}
actions.validate = () => {
  $("#valid").textContent = ""
  parse($("textarea", dialog).value)
  $("#error").textContent = ""
  $("#valid").textContent = "结构校验通过"
}
