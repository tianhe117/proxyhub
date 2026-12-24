import {healthText,canTest,detect} from "./health.js";
import {api} from "./api.js";
import {byId,el,button,select,editor,remove,label} from "./ui.js";

async function edit(item,refresh) {
  const input = el("textarea");
  input.spellcheck = false;
  input.rows = 10;
  input.placeholder = "name: 示例\ntype: socks5\nserver: 127.0.0.1\nport: 1080";
  input.required = true;
  if (item) input.value = (await api("nodes/"+item.id+"?include_yaml=true")).yaml;
  const result = el("p");
  input.oninput = () => result.replaceChildren();
  const validate = button("校验",async()=>{
    const yaml = input.value;
    try {
      await api("nodes/validate","POST",{yaml});
      if (input.value===yaml) result.textContent = "配置有效";
    } catch (error) {
      if (input.value===yaml) result.textContent = error.message;
    }
  });
  editor(item?"编辑自建节点":"新建节点","保存",async()=>{
    const yaml = input.value;
    await api(item?"nodes/"+item.id:"nodes",item?"PUT":"POST",{yaml});
    input.value="";
    await refresh();
  }).append(el("label","","单个 YAML 节点对象",input),el("div","bar",validate,result));
  input.focus();
}

const search = el("input");
search.placeholder = "搜索节点名称";
search.type = "search";
const protocol = select([]);
const source = select([]);
const health = select([["","全部状态"],["unknown","未检测"],["available","可用"],["unavailable","不可用"]]);

function options(box,title,values) {
  const value = box.value;
  box.replaceChildren(new Option(title,""));
  for (const v of new Set(values)) box.add(new Option(v,v));
  if (values.includes(value)) box.value=value;
}

export function renderNodes(data,locked,refresh,core) {
  const pool = byId("pool");
  const list = el("div");
  options(protocol,"全部协议",data.nodes.map(n=>n.type));
  options(source,"全部来源",data.nodes.map(n=>n.source_name||"自建"));
  const enabled=canTest(data);
  const selected=new Set();
  const test=ids=>detect(data,ids?{scope:"selected",node_ids:ids}:{scope:"all"},refresh);
  const batch=button("检测选中",()=>test([...selected]),true);
  const actions=el("div","bar");
  if (locked) actions.append(button("检测全部",()=>test(),!enabled||!data.nodes.length),batch,
    el("p","",enabled?"可跨筛选选择节点":"内核或控制接口不可用"));
  const hint = locked?"请先停止内核再修改节点":core.installed?"自建节点使用单个 YAML 对象":"校验和保存需要先安装内核";
  pool.replaceChildren(el("div","bar",el("p","grow",hint),button("新建节点",()=>edit(null,refresh),locked||!core.installed,"primary")),
    el("div","filters",search,source,protocol,health),actions,list);
  function filter() {
    list.replaceChildren();
    for (const n of data.nodes) {
      if (!n.name.toLowerCase().includes(search.value.toLowerCase()) ||
          protocol.value && protocol.value!==n.type ||
          source.value && source.value!==(n.source_name||"自建") ||
          health.value && health.value!==n.health) continue;
      const details = el("details","grow",el("summary","",label(data.nodes,n.id)),
        el("p","","服务器 · "+n.server+"\n端口 · "+(n.port??n.ports)+"\n检测时间 · "+(n.checked_at?new Date(n.checked_at*1000).toLocaleString():"—")+(n.error?"\n"+n.error:"")));
      const row = el("div","row",el("div","grow node-title",details),el("span","badge",n.type),el("p",n.health==="unavailable"?"danger":"",healthText(n)));
      if (locked) {
        const box=el("input");
        box.type="checkbox";
        box.disabled=!enabled;
        box.checked=selected.has(n.id);
        box.setAttribute("aria-label","选择 "+label(data.nodes,n.id));
        box.onchange=()=>{
          if (box.checked) selected.add(n.id);
          else selected.delete(n.id);
          batch.disabled=!selected.size;
          batch.textContent="检测选中"+(selected.size?" ("+selected.size+")":"");
        };
        row.firstChild.prepend(box);
        row.append(button("检测",()=>test([n.id]),!enabled));
      }
      if (!locked && n.subscription_id===null) row.append(button("编辑",()=>edit(n,refresh)),
        button("删除",()=>remove("nodes",n,refresh),false,"danger"));
      list.append(row);
    }
    if (!list.childElementCount) list.append(el("p","empty","暂无匹配节点"));
  }
  for (const field of [search,source,protocol,health]) field.oninput=filter;
  filter();
}
