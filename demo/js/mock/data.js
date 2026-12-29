export const defaults = {
  url: "https://www.gstatic.com/generate_204",
  timeout: 5,
  code: 204,
  active: 15,
  standby: 60,
  idle: 300,
  threshold: 3,
  limit: 10,
}
export const scenes = { normal: "日常使用", empty: "首次安装", fault: "故障与异常", large: "200 个节点" }
export const inboundHost = "0.0.0.0"
export const protocols = ["Mixed", "HTTP", "SOCKS5", "Shadowsocks", "VMess"]
const places = ["香港", "东京", "新加坡", "洛杉矶", "台北", "首尔", "大阪", "法兰克福"]
const kinds = ["Trojan", "VMess", "VLESS", "SS", "Hysteria2", "TUIC"]
export function catalog(sub) {
  const list = []
  for (let i = 0; i < sub.size; i++) {
    const index = i === sub.size - 1 && sub.rev % 2 ? sub.size : i
    list.push({
      name: places[index % 8] + " " + String(1 + Math.floor(index / 8)).padStart(2, "0"),
      type: kinds[(index + sub.id) % 6],
      host: `edge-${sub.id}-${index}.example.org`,
      port: index === 0 && sub.rev % 2 ? 8443 : 443,
    })
  }
  return list
}
export function seed(scene = "normal") {
  const now = Date.now(),
    fault = scene === "fault"
  const db = {
    scene,
    seq: 1000,
    service: true,
    version: "v1.19.12",
    previous: "v1.19.10",
    user: "admin",
    settings: { ...defaults },
    subs: [],
    nodes: [],
    ins: [],
    outs: [{ id: 1, name: "DIRECT", type: "DIRECT", pool: [], def: 0, current: 0 }],
    logs: [],
  }
  if (scene === "empty") return { ...db, version: "", previous: "" }
  let id = 0
  const sizes = scene === "large" ? [65, 60, 45, 25] : [24, 20, 16, 12]
  function add(source, info) {
    id++
    const status = id % 13 === 0 ? "未知" : id % 11 === 0 ? "失败" : "成功"
    db.nodes.push({
      ...info,
      id,
      source,
      status,
      ms: status === "成功" ? 22 + ((id * 17) % 196) : null,
      time: status === "未知" ? 0 : now - id * 800,
      via: "定时",
      reason: status === "失败" ? "请求超时" : "",
    })
  }
  ;["云帆网络", "星海专线", "北辰 Cloud", "远山网络"].forEach((name, i) => {
    const s = {
      name,
      id: i + 1,
      size: sizes[i],
      rev: 0,
      include: "",
      exclude: "",
      domain: `feed${i + 1}.example.org`,
      up: i + 1,
      down: [78, 139, 36, 98][i],
      total: [300, 150, 200, 100][i],
      expiry: now + [28, 3, 54, -2][i] * 86400000,
      sync: now - (i + 1) * 3600000,
      refresh: now - (i + 1) * 3200000,
      error: i === 3 ? "下载失败 · 订阅已过期" : "",
      offline: fault && i === 1,
    }
    db.subs.push(s)
    catalog(s).forEach((n) => add(s.id, n))
  })
  for (const name of ["东京专线", "家庭中继", "新加坡备用", "香港备用", "西雅图"]) {
    add(0, { name, type: "SS", host: `private-${id}.example.org`, port: 8388 })
  }
  const b = sizes[0] + 1,
    c = b + sizes[1]
  ;[
    ["日常上网", "AUTO", [1, b, 3, 5], 5],
    ["影音娱乐", "MANUAL", [2, 7, 4], 2],
    ["工作专线", "MANUAL", [b + 2, c, 8], b + 2],
    ["海外服务", "AUTO", [4, 6, id], id],
    ["游戏加速", "AUTO", [11, 13, id - 1], id - 1],
    ["临时测试", "MANUAL", [], 0],
  ].forEach(([name, type, pool, def], i) => {
    db.outs.push({
      id: i + 2,
      name,
      type,
      pool,
      def,
      current: 0,
      down: fault && i === 1,
      unknown: fault && i === 3,
    })
  })
  ;["家庭网关", "客厅电视", "办公电脑", "开发环境", "游戏主机", "移动设备", "本机直连", "备用入口"].forEach(
    (name, i) => {
      db.ins.push({
        id: i + 1,
        name,
        type: protocols[[0, 1, 2, 2, 0, 3, 0, 4][i]],
        host: inboundHost,
        port: 7890 + i,
        auth: i === 5 || i === 7,
        config:
          i === 7
            ? { alterId: 64, network: "ws", wsPath: "/demo/" }
            : i === 5
              ? { udp: true, cipher: "aes-256-gcm" }
              : i === 1
                ? {}
                : { udp: true },
        out: [2, 3, 4, 5, 6, 2, 1, 0][i],
      })
    },
  )
  const events = [
    ["选路", "日常上网 #2 已切换至香港 01 #1"],
    ["检测", "节点健康检测完成"],
    ["订阅", "云帆网络 #1 同步完成"],
    ["服务", "Gateway · 工作专线 #4 启动完成"],
    ["订阅", "远山网络 #4 下载失败，保留上次结果", "bad"],
    ["服务", "Provider · 星海专线 #2 已就绪"],
    ["内核", "Mihomo 版本校验通过"],
  ]
  for (let i = 0; i < 100; i++) {
    const [kind, msg, tone] = events[i % events.length]
    db.logs.push({ kind, msg, tone, time: now - 60000 * (i * 7 + 2) })
  }
  return db
}
