import {downloadFile} from "./sciauto-downloads.js";
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const actions={recode:"缺失码转为空值",exclude:"排除缺失观测",impute:"以固定值插补",restore:"还原历史版本",source:"原始文件"};
const className="rounded border bg-background px-2 py-1";
const option=(id,title)=>h("option",{key:id,value:id},title);
const select=(label,value,change,items)=>h("label",null,label,h(StudioSelect,{"aria-label":label,className,value,onChange:e=>change(e.target.value)},items));
const input=(label,value,change)=>h("label",null,label,h("input",{"aria-label":label,className,value,onChange:e=>change(e.target.value)}));
const button=(label,fn,disabled=false)=>h(Button,{type:"button",variant:"outline",size:"sm",disabled,onClick:fn},label);
const text=v=>JSON.stringify(v);
function cellValue(raw,field){
  if(field.storage==="string")return raw;
  if(!raw.trim()||!Number.isFinite(Number(raw)))throw Error("请填写有限数值");
  return Number(raw);
}

function RowTable({data}){
  const names=["原始行号",...data.fields.map(f=>f.name)];
  return h("div",{className:"max-h-56 overflow-auto"},h("table",{"aria-label":"清洗数据行",className:"text-left"},
    h("thead",null,h("tr",null,names.map((n,i)=>h("th",{key:i,className:"px-1"},n)))),
    h("tbody",null,data.rows.map(row=>h("tr",{key:row[0]},row.map((v,i)=>h("td",{key:i,className:"px-1 whitespace-nowrap"},text(v))))))));
}

function decision(action,reason,field,target,mode,code,value){
  const rule={action,reason:reason.trim()};
  if(action==="restore")return {...rule,target:Number(target)};
  rule.field=field.name;
  if(mode==="explicit")rule.code=cellValue(code,field);
  if(action==="impute")rule.value=cellValue(value,field);
  return rule;
}

function RuleForm({data,submit}){
  const [action,setAction]=R.useState("recode"),[field,setField]=R.useState(data.fields[0].name);
  const [mode,setMode]=R.useState("declared"),[code,setCode]=R.useState(""),[value,setValue]=R.useState("");
  const [reason,setReason]=R.useState(""),[target,setTarget]=R.useState("0"),[error,fail]=R.useState("");
  const def=data.fields.find(f=>f.name===field);
  function commit(){
    fail("");
    try{
      submit(decision(action,reason,def,target,mode,code,value));
    }catch(e){fail(e.message);}
  }
  const source=select("缺失码来源",mode,setMode,[option("declared","字段声明"),option("explicit","手工指定原始编码")]);
  return h("div",{className:"grid gap-1"},select("清洗操作",action,setAction,Object.entries(actions).filter(([id])=>id!=="source").map(([k,v])=>option(k,v))),
    action==="restore"?select("还原到版本",target,setTarget,data.versions.map(v=>option(v.n,"v"+v.n))):
      h(R.Fragment,null,select("清洗字段",field,setField,data.fields.map(f=>option(f.name,f.name))),source,
        mode==="explicit"?input("原始缺失码",code,setCode):h("p",null,"字段声明 "+text(def.missing)),
        action==="impute"&&input("固定插补值",value,setValue)),
    input("清洗理由",reason,setReason),button("保存新的清洗版本",commit,!reason.trim()),error&&h("p",{role:"alert"},error));
}

function audit(data){
  const v=data.versions[data.version],r=v.rule;
  return h("section",{"aria-label":"清洗执行记录"},h("p",null,actions[r.action]+" · "+r.reason),
    h("p",null,"决定 "+text(r)),h("p",null,"源 SHA-256 "+data.sha),h("p",null,"版本 SHA-256 "+v.digest),
    h("p",null,"保存时间 "+v.at),h("p",null,"受影响的原始行号 "+(data.changed.join(", ")||"无")));
}

async function download(data,get){
  const v=data.versions[data.version],rows=[];
  for(let page=0;page*100<v.size;page++){
    const part=await get(data.version,page);
    rows.push(...part.rows);
  }
  const value={source:data.path,sourceSha256:data.sha,profile:data.profile,fields:data.fields,
    version:data.version,history:data.versions.slice(0,data.version+1),rows};
  return downloadFile(data.path.split(/[\\/]/).pop()+".v"+data.version+".json",new Blob([JSON.stringify(value)],{type:"application/json"}));
}

function Workspace({id,scope,request}){
  const [data,setData]=R.useState(null),[busy,lock]=R.useState(false),[error,fail]=R.useState(""),[message,say]=R.useState("");
  const retry=R.useRef(null);
  const call=(method,params)=>request("clean-"+method,{...scope,source:id,...params});
  const get=(version,page=0)=>call("view",{version,page});
  R.useEffect(()=>{let current=true;get(null).then(v=>{if(current)setData(v);},e=>{if(current)fail(e.message);});return ()=>{current=false;};},[id]);
  async function run(op){
    lock(true);fail("");say("");
    try{await op();}catch(e){fail(e.message);}finally{lock(false);}
  }
  function submit(rule){return run(async()=>{
    const base=data.version,key=text([base,rule]);
    if(retry.current?.key!==key)retry.current={key,intent:crypto.randomUUID().replaceAll("-","")};
    const v=await call("apply",{base,rule,intent:retry.current.intent});
    setData(await get(v.version));retry.current=null;
  });}
  async function replay(){
    const v=await call("replay",{version:data.version});
    say("逐步复算一致 · v"+v.version+" · "+v.digest);
  }
  const go=(version,page=0)=>run(async()=>setData(await get(version,page)));
  return h("fieldset",{disabled:busy,"aria-label":"可逆清洗",className:"space-y-2 rounded border p-2"},
    data&&h(VersionView,{data,go,submit,replay:()=>run(replay),exportFile:()=>run(()=>download(data,get))}),
    error&&h("p",{role:"alert"},error),message&&h("p",{role:"status"},message));
}

function VersionView({data,go,submit,replay,exportFile}){
  const options=data.versions.map(v=>option(v.n,"v"+v.n+" · "+actions[v.rule.action]+" · "+v.size+" 行"));
  return h(R.Fragment,null,h("p",null,data.path),select("清洗版本",data.version,v=>go(Number(v)),options),
    audit(data),h(RowTable,{data}),h(Pager,{data,go:n=>go(data.version,n)}),
    button("从原始快照复算",replay),button("导出本版本 JSON",exportFile),
    data.version===data.versions.length-1&&h(RuleForm,{data,submit}));
}

function Pager({data,go}){
  const pages=Math.ceil(data.versions[data.version].size/100);
  if(pages<=1)return null;
  return h("div",null,button("上一页",()=>go(data.page-1),data.page===0)," "+(data.page+1)+"/"+pages+" ",
    button("下一页",()=>go(data.page+1),data.page+1===pages));
}

export function CleanStart({source,scope,request,sha}){
  const [id,choose]=R.useState(""),[busy,lock]=R.useState(false),[error,fail]=R.useState("");
  async function open(){
    lock(true);fail("");
    try{choose((await request("clean-start",{...scope,item:source,checksum:sha})).id);}catch(e){fail(e.message);}finally{lock(false);}
  }
  return h("div",null,button(id?"收起清洗":"打开可逆清洗",id?()=>choose(""):open,busy),error&&h("p",{role:"alert"},error),id&&h(Workspace,{id,scope,request,key:id}));
}

export function CleanHistory({scope,request}){
  const [items,set]=R.useState(null),[id,choose]=R.useState(""),[error,fail]=R.useState("");
  async function open(){
    fail("");choose("");
    if(items){set(null);return;}
    try{set(await request("clean-list",scope));}catch(e){fail(e.message);}
  }
  return h("div",{className:"text-sm"},button(items?"收起清洗记录":"会话清洗记录",open),error&&h("p",{role:"alert"},error),
    items&&h("div",null,items.length?items.map(row=>h(Button,{type:"button",variant:"ghost",key:row.id,onClick:()=>choose(row.id)},row.path+" · "+row.sha.slice(0,12))):"本会话尚无清洗记录",
      id&&h(Workspace,{id,key:id,scope,request})));
}
