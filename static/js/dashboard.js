import {renderSubscriptions} from "./subscriptions.js";
import {api,notify} from "./api.js";
import {renderLogs} from "./logs.js";
import {byId,el,link,button} from "./ui.js";
import {renderGroups} from "./outbounds.js";
import {renderNodes} from "./nodes.js";
import {renderInputs} from "./inbounds.js";

let revision = 0;
const text = (id, value) => document.getElementById(id).textContent = value;

export async function refresh() {
  const current = ++revision;
  const [status, events, settings,core] = await Promise.all([
    api("status"), byId("logs").hidden ? null : api("events?limit=100"), api("settings"),api("core")
  ]);
  if (current!==revision) return;
  const running = status.process === "running";
  const active = status.management==="running";
  const locked = active || running || !!status.operation || status.process==="unknown";
  const process = {running:"运行中",stopped:"未启动",exited:"已退出",unknown:"待核实"}[status.process];
  const op = {start:"启动中",restart:"重启中",stop:"停止中"}[status.operation];
  text("state", (active?"要求运行":"已停止")+" · 进程"+process+(op?" · "+op:""));
  text("process",process);
  text("version",core.version || core.error);
  for (const id of ["preferences","account"]) {
    for (const input of byId(id).elements) input.disabled = locked;
    byId(id).querySelector(".actions p").textContent = locked?"请先停止内核再修改":id==="preferences"?"下次启动内核时生效":"修改后所有设备需重新登录";
  }
  const operate = async action => {
    if (action==="restart" && !confirm("重启会中断所有出站并重新检查配置，确认继续？")) return;
    try { await api("runtime/"+action,"POST",action==="restart"?{confirm:true}:undefined); }
    finally { await refresh(); }
    if (action==="restart") notify("内核已重启");
  };
  const actions = el("div","bar");
  if (active || running) {
    actions.append(button("停止",()=>operate("stop"),!!status.operation,"primary"));
    if (active) actions.append(button("重启内核",()=>operate("restart"),!!status.operation));
    if (active && running) actions.append(button("断开全部连接",async()=>{
      if (!confirm("所有出站的已有连接都会中断，应用可立即重连。确认断开全部连接？")) return;
      await api("runtime/disconnect","POST",{confirm:true});
      await refresh();
      notify("已断开全部连接，内核继续运行");
    },!!status.operation || status.control!=="ok","danger"));
  } else {
    actions.append(button("启动内核",()=>operate("start"),locked || !core.installed || !status.routes.length,"primary"));
    if (!core.installed) actions.append(link(core.error+" · 查看详情","settings"));
    else if (!status.routes.length) actions.append(link("请先绑定路由","routes"));
  }
  byId("controls").replaceChildren(actions);
  if (status.last_error || status.control==="error") byId("controls").append(el("p","danger",status.last_error || "控制接口查询异常"),link("查看入站","inputs"));
  if (!byId("subscriptions").hidden) renderSubscriptions(status,locked,refresh,core);
  renderInputs(status,locked,refresh);
  if (!byId("pool").hidden) renderNodes(status,locked,refresh,core);
  renderGroups(status,locked,refresh);
  if (location.hash==="#groups" && sessionStorage.focusGroup) {
    const row = byId("group-"+sessionStorage.focusGroup);
    row?.querySelector("details")?.setAttribute("open","");
    row?.scrollIntoView({block:"center"});
    sessionStorage.removeItem("focusGroup");
  }
  text("management", "在线");
  const {listen, port} = settings.web;
  text("address", (listen.includes(":") ? "[" + listen + "]" : listen) + ":" + port);
  for (const name of ["nodes","inbounds","outbounds"]) text(name, status[name].length);

  if (events) renderLogs(events);
}
