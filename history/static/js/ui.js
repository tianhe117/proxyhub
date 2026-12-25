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

export async function remove(resource,item,refresh) {
  const preview = await api("deletions/preview","POST",{resource,id:item.id});
  if (await confirmPreview(preview)) await refresh();
}

export function label(items,id) {
  const item = items.find(i=>i.id===id);
  if (!item) return id?"#"+id:"—";
  return item.name+("subscription_id" in item?" · "+(item.source_name||"自建"):"")+" #"+id;
}

export async function confirmPreview(preview) {
  if (!preview.summary) throw Error("缺少变更预览，请重启管理服务并刷新页面");
  const path = "previews/"+preview.preview_token;
  const dialog = el("dialog","card preview",el("h2","","变更预览"),el("p","",preview.summary));
  if (preview.action.endsWith("_subscription")) {
    const counts=el("div","bar");
    dialog.prepend(counts);
    for (const [key,title] of Object.entries({added:"新增",changed:"修改",removed:"删除",skipped:"跳过"})) {
      const items=preview.nodes[key];
      counts.append(el("span",key==="removed"?"danger":"badge",title+" "+items.length));
      if (!items.length) continue;
      const details=el("details","",el("summary","",title+" · "+items.length));
      details.open=key==="removed"||key==="skipped";
      for (const item of items) details.append(el("p","",[item.position?"第 "+item.position+" 项":"",item.name,item.id?"#"+item.id:"",item.reason,item.fields?.join("、")].filter(Boolean).join(" · ")));
      dialog.append(details);
    }
  }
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
