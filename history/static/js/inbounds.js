import {currentText} from "./health.js";
import {choose} from "./outbounds.js";
import {api} from "./api.js";
import {byId,el,button,field,link,select,editor,remove,label} from "./ui.js";

const types = {mixed:"Mixed",http:"HTTP",socks:"SOCKS5",shadowsocks:"Shadowsocks",vmess:"VMess"};
const value = label => label.lastChild.value;
function edit(item,refresh) {
  const name = field("名称",item?.name);
  const kind = select(Object.entries(types),item?.kind);
  const listen = field("监听地址",item?.listen || "127.0.0.1");
  const port = field("端口",item?.port,"number");
  Object.assign(port.lastChild,{min:1,max:65535});
  const mode = el("label");
  const credentials = el("div");
  function configure() {
    const options = [["set","设置认证"]];
    if (["mixed","http","socks"].includes(kind.value)) options.unshift(["none","无认证"]);
    if (item?.kind===kind.value) options.unshift(["keep","保留原设置"]);
    const choice = select(options);
    mode.replaceChildren("认证方式",choice);
    choice.onchange = () => {
      credentials.replaceChildren();
      if (choice.value==="none") credentials.append(el("p","","无认证时建议仅监听本机回环地址"));
      if (choice.value!=="set") return;
      if (kind.value==="shadowsocks") {
        credentials.append(field("加密方式","aes-128-gcm"),field("密码","","password"));
        return;
      }
      const add = () => {
        const row = el("div","row",field("用户名"));
        if (kind.value==="vmess") row.append(field("UUID"),field("alterId",0,"number"));
        else row.append(field("密码","","password"));
        if (credentials.childElementCount>1) row.append(button("移除",()=>row.remove()));
        credentials.insertBefore(row,credentials.lastChild);
      };
      credentials.append(button("添加用户",add));
      add();
    };
    choice.onchange();
  }
  kind.onchange = configure;
  configure();
  const content = editor(item?"编辑入站":"新建入站","保存",async () => {
    const body = {name:value(name),kind:kind.value,listen:value(listen),port:Number(value(port))};
    if (value(mode)==="none") body.auth={users:[]};
    if (value(mode)==="set") {
      if (kind.value==="shadowsocks") {
        body.auth={cipher:value(credentials.firstChild),password:value(credentials.lastChild)};
      } else {
        body.auth={users:[...credentials.querySelectorAll(".row")].map(row=>{
          const [username,secret,id] = [...row.querySelectorAll("input")].map(x=>x.value);
          return kind.value==="vmess"?{username,uuid:secret,alterId:Number(id)}:{username,password:secret};
        })};
      }
    }
    await api(item?"inbounds/"+item.id:"inbounds",item?"PUT":"POST",body);
    await refresh();
  });
  content.append(name,el("label","","协议",kind),listen,port,mode,credentials);
}

export function describe(i) {
  const host = i.listen.includes(":")?"["+i.listen+"]":i.listen;
  return el("div","grow",el("b","",i.name+" #"+i.id),el("p","",types[i.kind]+" · "+host+":"+i.port));
}

export function renderInputs(data,locked,refresh) {
  const inputs = byId("inputs");
  const routes = byId("routes");
  const traffic = byId("traffic-rows");
  const hint = locked?"请先停止内核再修改配置":"未绑定的入站不会监听";
  inputs.replaceChildren(el("div","bar",el("p","grow",hint),button("新建入站",()=>edit(null,refresh),locked,"primary")));
  routes.replaceChildren(el("div","bar",el("p","grow",hint),link("管理入站","inputs")));
  traffic.replaceChildren();
  if (!data.inbounds.length) traffic.append(el("div","row",el("p","grow","暂无入站"),link("管理入站","inputs")));
  for (const i of data.inbounds) {
    const group = data.outbounds.find(g=>g.id===i.target?.id);
    const target = group?label(data.outbounds,group.id):i.bound?"DIRECT":"未绑定";
    inputs.append(el("div","row",describe(i),el("p","",i.auth_configured?"已设置认证":"无认证"),
      link(target,"routes"),button("编辑",()=>edit(i,refresh),locked),
      button("删除",()=>remove("inbounds",i,refresh),locked,"danger")));
    const route = el("div","row",describe(i),el("b","",target));
    if (i.bound) route.append(button("解除绑定",()=>remove("routes",i,refresh),locked));
    if (!i.bound || data.outbounds.length) route.append(button(i.bound?"改绑":"绑定",()=>{
      const choice = select([["","请选择出站"],["direct","DIRECT · 直连"],
        ...data.outbounds.map(g=>[g.id,label(data.outbounds,g.id)])],i.bound?(group?.id||"direct"):"");
      choice.required = true;
      editor("绑定路由",i.bound?"确认改绑":"确认绑定",async()=>{
        const target = choice.value==="direct"?{kind:"direct"}:{kind:"outbound",id:Number(choice.value)};
        await api(i.bound?"routes/"+i.id:"routes",i.bound?"PUT":"POST",{inbound_id:i.id,target});
        await refresh();
      }).append(describe(i),el("label","","出站",choice));
    },locked));
    routes.append(route);
    const listening = i.bound && data.management==="running" && data.process==="running";
    const row = el("div","row",describe(i),el("p","",listening?"监听中":"未监听"));
    if (group) {
      const jump = link(target+" · "+group.kind.toUpperCase(),"groups");
      jump.onclick = ()=>sessionStorage.setItem("focusGroup",group.id);
      row.append(jump,el("p",group.all_unavailable?"grow danger":"grow",listening?currentText(group,data):"—"));
      if (listening && group.kind==="manual" && group.node_ids.length>1) row.append(button("切换节点",()=>choose(group,data,refresh)));
    } else row.append(el("span","badge",target));
    traffic.append(row);
  }
}
