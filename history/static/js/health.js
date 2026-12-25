import {api} from "./api.js";
import {el,label,button} from "./ui.js";

export function healthText(node) {
  if (!node || node.health==="unknown") return "未检测";
  const status=node.health==="available"?"可用":"不可用";
  return status+(node.delay_ms!=null?" · "+node.delay_ms+" ms":"");
}

export function currentText(group,data) {
  if (data.control==="error") return "控制接口查询异常";
  const node=data.nodes.find(n=>n.id===group.current_node_id);
  if (!node) return "选择未知";
  return label(data.nodes,node.id)+" · "+healthText(node)+(group.all_unavailable?" · 全组不可用":"");
}

export function canTest(data) {
  return data.management==="running" && data.process==="running" && !data.operation && data.control==="ok";
}

export async function detect(data,body,refresh) {
  if (!confirm("检测结果可能改变共享节点所在 AUTO 出站的选择。确认检测？")) return;
  const dialog=el("dialog","card detection",el("h2","","人工检测"),el("p","","正在通过 Mihomo 检测…"));
  document.body.append(dialog);
  dialog.oncancel=event=>event.preventDefault();
  dialog.onclose=()=>dialog.remove();
  dialog.showModal();
  try {
    const result=await api("nodes/test","POST",body);
    const available=result.items.filter(n=>n.health==="available").length;
    if (result.generation!==data.generation) throw Error("运行周期已变化，请重新查询");
    dialog.replaceChildren(el("h2","",available+" / "+result.items.length+" 个节点可用"));
    for (const n of result.items) {
      const state=n.health==="unknown"?"":healthText(n);
      dialog.append(el("div","row",el("span","grow",label(data.nodes,n.node_id)),
        el("span",n.error?"danger":"badge",[state,n.error].filter(Boolean).join(" · "))));
    }
  } catch (error) {
    dialog.replaceChildren(el("p","danger",error.message));
  } finally {
    dialog.oncancel=null;
    dialog.append(el("div","actions",button("关闭",()=>dialog.close())));
    await refresh();
  }
}
