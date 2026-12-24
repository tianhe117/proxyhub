import {api,run} from "./api.js";

export const byId = id => document.getElementById(id);
export function el(tag, className="", ...children) {
  const node = document.createElement(tag);
  node.className = className;
  node.append(...children);
  return node;
}
export function button(title, task, disabled=false, style="") {
  const b = el("button",style,title);
  b.type = "button";
  b.disabled = disabled;
  b.onclick = () => run(b,task);
  return b;
}
export function link(title,hash) {
  const a = el("a","",title);
  a.href = "#"+hash;
  return a;
}
export function select(options,value) {
  const box = el("select");
  for (const [key,title] of options) box.add(new Option(title,key));
  if (value!==undefined) box.value = value;
  return box;
}
export function field(title,value="",type="text") {
  const input = el("input");
  Object.assign(input,{type,value,required:true,autocomplete:"off"});
  return el("label","",title,input);
}
export function editor(title,submit,save,wide=false) {
  const dialog = document.querySelector("dialog");
  dialog.classList.toggle("large",wide);
  const content = el("div");
  const feedback = el("p","danger");
  const ok = el("button","primary",submit);
  const close = button("取消",async () => dialog.close());
  const form = el("form","",el("h2","",title),content,feedback,el("div","actions",close,ok));
  dialog.replaceChildren(form);
  dialog.onclose = () => { if (!dialog.open) dialog.replaceChildren(); };
  dialog.oncancel = event => { if (ok.disabled) event.preventDefault(); };
  form.onsubmit = async event => {
    event.preventDefault();
    if (ok.disabled) return;
    ok.disabled = close.disabled = true;
    try {
      if (await save() !== false) dialog.close();
    } catch (error) {
      feedback.textContent = error.message;
      feedback.scrollIntoView({block:"nearest"});
    } finally {
      ok.disabled = close.disabled = false;
    }
  };
  dialog.showModal();
  return content;
}

export async function remove(resource,item,data,refresh) {
  const preview = await api("deletions/preview","POST",{resource,id:item.id});
  if (await confirmPreview(preview,data,(resource==="routes"?"解除绑定":"删除")+"「"+item.name+"」？")) await refresh();
}

export function label(items,id) {
  const item = items.find(i=>i.id===id);
  if (!item) return id?"#"+id:"—";
  return item.name+("subscription_id" in item?" · "+(item.source_name||"自建"):"")+" #"+id;
}

export async function confirmPreview(preview,data,title) {
  const path = "previews/"+preview.preview_token;
  const lines = [title];
  for (const id of preview.affected_outbound_ids) {
    const deleted = preview.removed_outbound_ids.includes(id);
    lines.push((deleted?"删除出口":"更新成员")+" · "+label(data.outbounds,id));
  }
  for (const change of preview.default_changes) {
    lines.push(label(data.outbounds,change.outbound_id)+" 默认节点从 "+label(data.nodes,change.from)+" 改为 "+label(data.nodes,change.to));
  }
  for (const id of preview.removed_route_inbound_ids) {
    lines.push("移除路由 · "+label(data.inbounds,id));
  }
  const dialog = el("dialog","card preview",el("h2","","变更预览"),el("p","",lines.join("\n")));
  const cancel = button("取消",()=>dialog.close());
  const approve = button("确认变更",()=>dialog.close("yes"),false,"primary");
  dialog.append(el("div","actions",cancel,approve));
  document.body.append(dialog);
  const confirmed = await new Promise(resolve=>{
    dialog.onclose = ()=>resolve(dialog.returnValue==="yes");
    dialog.showModal();
  });
  dialog.remove();
  if (!confirmed) {
    await api(path,"DELETE");
    return false;
  }
  await api(path+"/confirm","POST");
  return true;
}
