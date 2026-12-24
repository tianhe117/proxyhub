import {api} from "./api.js";

const text = (id, value) => document.getElementById(id).textContent = value;

export async function refresh() {
  const [status, events, settings] = await Promise.all([
    api("status"), api("events?limit=6"), api("settings")
  ]);
  const running = status.process === "running";
  text("state", status.operation || (running ? "代理运行中" : "代理已停止"));
  text("process", running ? "运行中" : "未启动");
  text("management", "在线");
  const {listen, port} = settings.web;
  text("address", (listen.includes(":") ? "[" + listen + "]" : listen) + ":" + port);
  for (const name of ["nodes","inbounds","outbounds"]) text(name, status[name].length);

  const rows = events.items.map(event => {
    const row = document.createElement("li");
    const time = document.createElement("time");
    const date = new Date(event.time * 1000);
    time.dateTime = date.toISOString();
    time.title = date.toLocaleString("zh-CN");
    time.textContent = date.toLocaleTimeString("zh-CN", {hour12:false});
    const dot = document.createElement("i");
    if (event.message.includes("失败")) dot.className = "warning";
    row.append(dot, event.message, time);
    return row;
  });
  document.getElementById("events").replaceChildren(...rows);
}
