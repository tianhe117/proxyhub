export function renderLogs(events) {
  const today = new Date().toLocaleDateString("zh-CN");
  const rows = events.items.map(event => {
    const row = document.createElement("li");
    const time = document.createElement("time");
    const date = new Date(event.time * 1000);
    time.dateTime = date.toISOString();
    time.title = date.toLocaleString("zh-CN");
    const day = date.toLocaleDateString("zh-CN");
    const clock = date.toLocaleTimeString("zh-CN", {hour12:false});
    time.textContent = day === today ? clock : day+"\n"+clock;
    const dot = document.createElement("i");
    if (event.message.includes("失败")) dot.className = "warning";
    row.append(dot, event.message, time);
    return row;
  });
  document.getElementById("events").replaceChildren(...rows);
}
