import {api,notify} from "./api.js";
import {byId,el,button,field,editor,remove,label,confirmPreview} from "./ui.js";

function edit(item,refresh) {
  const name = field("订阅名称",item?.name);
  const url = field("HTTPS 订阅地址","","password");
  url.lastChild.required = !item;
  url.lastChild.placeholder = item?"留空保留原地址":"https://…";
  function terms(title,value="") {
    const input = el("textarea");
    input.rows=2;
    input.value=value;
    return el("label","",title,input);
  }
  const include = terms("包含关键词",item?.include_terms);
  const exclude = terms("排除关键词",item?.exclude_terms);
  editor(item?"编辑订阅":"新建订阅","保存",async()=>{
    const body = {name:name.lastChild.value,include_terms:include.lastChild.value,exclude_terms:exclude.lastChild.value};
    if (url.lastChild.value) body.url=url.lastChild.value;
    await api(item?"subscriptions/"+item.id:"subscriptions",item?"PUT":"POST",body);
    url.lastChild.value="";
    await refresh();
  }).append(name,url,include,exclude,el("p","","用逗号或换行分隔，忽略大小写，排除优先。保存后需手动同步才会更新节点。"));
}

const date = t => t && t<=8640000000000?new Date(t*1000).toLocaleString():"未知";
function bytes(n) {
  if (n==null) return "未知";
  const i = Math.min(4,Math.floor(Math.log(Math.max(1,n))/Math.log(1024)));
  return Number((n/1024**i).toFixed(2))+" "+["B","KiB","MiB","GiB","TiB"][i];
}

export function renderSubscriptions(data,locked,refresh,core) {
  const page=byId("subscriptions");
  const hint=locked?"运行中仅可刷新用量":core.installed?"刷新只更新用量与到期时间，同步需预览确认":"同步需要先安装内核";
  page.replaceChildren(el("div","bar",el("p","grow",hint),button("新建订阅",()=>edit(null,refresh),locked,"primary")));
  for (const s of data.subscriptions) {
    const path="subscriptions/"+s.id+"/";
    const used=s.upload_bytes==null || s.download_bytes==null?null:s.upload_bytes+s.download_bytes;
    const info=el("div","grow",el("b","",label(data.subscriptions,s.id)+" · "+s.node_count+" 个节点"),
      el("p","","已用 "+bytes(used)+" / "+bytes(s.total_bytes)+" · 到期 "+date(s.expires_at)),
      el("p","","刷新 "+date(s.refreshed_at)+" · 同步 "+date(s.synced_at)));
    const sync=async()=>{
      try {
        const preview=await api(path+"sync-preview","POST");
        if (await confirmPreview(preview)) {
          await refresh();
          notify("订阅已同步");
        }
      } catch (error) {
        if (error.code==="preview_stale" && confirm("预览已失效，重新获取并预览？")) return sync();
        if (error.skipped?.length) error.message+=" · "+error.skipped.map(n=>"第 "+n.position+" 项 "+n.reason).join("，");
        throw error;
      }
    };
    page.append(el("div","row",info,button("刷新",async()=>{
      await api(path+"refresh","POST");
      await refresh();
      notify("订阅用量已刷新");
    }),button("同步",sync,locked||!core.installed),button("编辑",()=>edit(s,refresh),locked),
    button("删除",()=>remove("subscriptions",s,refresh),locked,"danger")));
  }
  if (!data.subscriptions.length) page.append(el("p","empty","暂无订阅"));
}
