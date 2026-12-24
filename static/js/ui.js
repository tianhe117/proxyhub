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
export function editor(title,submit,save) {
  const dialog = document.querySelector("dialog");
  const content = el("div");
  const feedback = el("p","danger");
  const ok = el("button","primary",submit);
  const close = button("取消",async () => dialog.close());
  const form = el("form","",el("h2","",title),content,feedback,el("div","actions",close,ok));
  dialog.replaceChildren(form);
  dialog.onclose = () => dialog.replaceChildren();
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
  const path = "previews/"+preview.preview_token;
  const lines = [(resource==="routes"?"解除绑定":"删除")+"「"+item.name+"」？"];
  for (const id of preview.removed_route_inbound_ids) {
    lines.push("移除路由 · "+data.inbounds.find(i=>i.id===id).name+" #"+id);
  }
  if (!confirm(lines.join("\n"))) return api(path,"DELETE");
  await api(path+"/confirm","POST");
  await refresh();
}
