import {api} from "./api.js";
import {byId,el,button,field,select,editor,remove,label,link,confirmPreview} from "./ui.js";

function edit(item,data,refresh) {
  const name = field("出站名称",item?.name);
  const ids = [...(item?.node_ids||[])];
  const selected = el("div");
  const available = el("div");
  const source = select([["","全部来源"],...new Map(data.nodes.map(n=>[n.subscription_id||"custom",n.source_name||"自建"]))]);
  const search = el("input");
  search.type = "search";
  search.placeholder = "查找节点";
  const defaults = select([]);
  const node = id => label(data.nodes,id);
  function move(from,to) {
    const [id] = ids.splice(from,1);
    ids.splice(to,0,id);
    render();
  }
  function render() {
    const previous = Number(defaults.value)||item?.default_node_id;
    defaults.replaceChildren(...ids.map(id=>new Option(node(id),id)));
    if (ids.includes(previous)) defaults.value=previous;
    selected.replaceChildren();
    available.replaceChildren();
    for (const n of data.nodes) {
      if (ids.includes(n.id) || source.value && source.value!==String(n.subscription_id||"custom") ||
          !n.name.toLowerCase().includes(search.value.toLowerCase())) continue;
      available.append(el("div","member",el("span","grow",node(n.id)),button("加入",()=>{ids.push(n.id);render();})));
    }
    ids.forEach((id,i)=>{
      const row = el("div","member",el("span","grow",(i+1)+". "+node(id)),
        button("上移",()=>move(i,i-1),i===0),button("下移",()=>move(i,i+1),i===ids.length-1),
        button("移除",()=>{ids.splice(i,1);render();}));
      row.draggable = true;
      row.ondragstart = e => e.dataTransfer.setData("application/x-member",String(i));
      row.ondragover = e => e.preventDefault();
      row.ondrop = e => {
        e.preventDefault();
        const from = e.dataTransfer.getData("application/x-member");
        if (from!=="") move(Number(from),i);
      };
      selected.append(row);
    });
    if (!ids.length) selected.append(el("p","","请至少加入一个节点"));
  }
  source.onchange = search.oninput = render;
  render();
  const content = editor(item?"编辑手动出站":"新建手动出站","保存",async()=>{
    if (!ids.length) throw Error("请至少加入一个节点");
    const result = await api(item?"outbounds/"+item.id:"outbounds",item?"PUT":"POST",
      {name:name.lastChild.value,kind:"manual",node_ids:ids,default_node_id:Number(defaults.value)});
    if (result.preview_token && !await confirmPreview(result)) return false;
    await refresh();
  },true);
  content.append(name,el("div","columns",el("div","",el("h2","","可用节点"),source,search,available),
    el("div","",el("h2","","已选成员"),selected)),el("label","","下次启动默认节点",defaults));
}

export function choose(group,data,refresh) {
  const node = id=>label(data.nodes,id);
  const live = data.management==="running" && group.inbound_ids.length>0;
  const target = select(group.node_ids.map(id=>[id,node(id)]),group.current_node_id||group.default_node_id);
  const result = el("p","danger");
  const confirm = live?"确认切换":"设置下次默认节点";
  const content = editor(group.name,confirm,async()=>{
    try {
      await api("outbounds/"+group.id+"/selection","PUT",{
        node_id:Number(target.value), generation:data.generation, inbound_ids:group.inbound_ids
      });
    } catch (error) {
      result.textContent=error.message;
      if (error.applied===true) result.append("\n当前使用 "+node(error.current_node_id)+"\n下次启动 "+node(error.default_node_id));
      result.append(button("重新查询",async()=>{await refresh();document.querySelector("dialog").close();}));
      return false;
    }
    await refresh();
  });
  const entries = group.inbound_ids.map(id=>label(data.inbounds,id)).join("、");
  content.append(el("p","",entries?"影响入站 · "+entries:"未绑定入站"),el("label","","选择节点",target),result);
}

export function renderGroups(data,locked,refresh) {
  const page = byId("groups");
  const hint = locked?"请先停止内核再调整成员或顺序":data.nodes.length?"手动出站可供多个入站共享":"请先创建节点";
  page.replaceChildren(el("div","bar",el("p","grow",hint),link("管理节点","pool"),
    button("新建出站",()=>edit(null,data,refresh),locked||!data.nodes.length,"primary")),
    el("div","row",el("b","grow","DIRECT"),el("p","","内置直连 · 只读")));
  for (const g of data.outbounds) {
    const active = data.management==="running" && g.inbound_ids.length;
    const entries = g.inbound_ids.map(id=>label(data.inbounds,id)).join("、");
    const details = el("details","grow",el("summary","",label(data.outbounds,g.id)+" · MANUAL · "+g.node_ids.length+" 个节点"),
      el("p","",g.node_ids.map((id,i)=>(i+1)+". "+label(data.nodes,id)).join("\n")));
    const info = el("div","grow",details,el("p","","入站 · "+(entries||"未绑定")),
      el("p","","当前使用 · "+(active?label(data.nodes,g.current_node_id):"—")),
      el("p","","下次启动 · "+label(data.nodes,g.default_node_id)));
    const row = el("div","row",info);
    row.id="group-"+g.id;
    if (g.node_ids.length>1) row.append(button(active?"切换节点":"设置下次默认节点",()=>choose(g,data,refresh),!!data.operation));
    row.append(button("编辑",()=>edit(g,data,refresh),locked),button("删除",()=>remove("outbounds",g,refresh),locked,"danger"));
    page.append(row);
  }
}
