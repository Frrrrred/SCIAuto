import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement,css="rounded border bg-background px-2 py-1";
const option=(value,label)=>h("option",{key:value,value},label);
const select=(label,value,change,options)=>h("label",{className:"grid gap-1"},label,h(StudioSelect,{"aria-label":label,className:css,value,onChange:e=>change(e.target.value)},options));
const languages={Python:{initial:"print(len(rows))",hint:"rows 是按字段名读取的观测列表，row_ids 是原始行号。"},
  R:{initial:"print(nrow(rows))",hint:"rows 是数据框，row_ids 是原始行号。数值缺失和字符缺失均以相应类型的 NA 表示。"}};
function Inputs({lang,sources,source,version,choose,setVersion}){
  const src=sources.find(s=>s.id===source);
  return h("div",{className:"grid grid-cols-2 gap-2"},
    select(lang+" 数据源",source,choose,[option("","无工程输入"),...sources.map(s=>option(s.id,s.path+" · "+s.sha.slice(0,12)))]),
    src&&select(lang+" 输入版本",version,n=>setVersion(Number(n)),src.versions.map(v=>option(v.n,"v"+v.n+" · "+v.size+" 行"))));
}

function Outputs({result}){
  return h(R.Fragment,null,Object.entries(result.output||{}).filter(([,v])=>v).map(([key,value])=>
    h("div",{key},key,h("pre",{"aria-label":key,className:"whitespace-pre-wrap"},value))),
    result.truncated&&h("p",null,"文本输出已达到保留上限。"));
}

function Exception({lang,error}){
  const position=error.line==null?"":(" · 第 "+error.line+" 行");
  return h("div",null,h("p",{"aria-label":lang+" 错误"},error.name+position+" · "+error.message),
    h("details",null,h("summary",null,"内核回溯"),h("pre",{className:"whitespace-pre-wrap"},error.trace)));
}

function Outcome({lang,result}){
  if(!result)return null;
  return h(R.Fragment,null,h(Outputs,{result}),result.error&&h(Exception,{lang,error:result.error}),result.message&&h("p",null,result.message));
}

function Environment({lang,item}){
  const r=item.result,version=r?.[lang.toLowerCase()];
  return h("details",null,h("summary",null,"输入摘要和运行环境"),
    h("p",null,"输入 SHA-256 "+item.input.dataSha),h("p",null,"代码 SHA-256 "+item.codeSha),
    h("p",null,"内核镜像 "+item.image),h("p",null,"驱动 SHA-256 "+item.driver),
    version&&h("p",null,(version.startsWith(lang+" ")?version:lang+" "+version)+" · "+JSON.stringify(r.packages)));
}

function Receipt({lang,item}){
  const source=item.input,status=({ok:"成功",error:"代码报错",unconfirmed:"执行未确认"})[item.result?.status];
  return h("article",{"aria-label":lang+" 执行记录","data-intent":item.intent,"data-code-sha":item.codeSha,
    "data-result-sha":item.resultSha||"","data-input-sha":source.dataSha,className:"space-y-1 rounded border p-2"},
    h("p",null,source.path?source.path+" · v"+source.version+" · "+source.rows+" 行":"无工程输入"),
    h("p",{"aria-label":"运行时间"},item.started+" · "+(item.ended||"执行结果尚未确认")),
    h("p",{"aria-label":"执行状态"},status||"执行结果尚未确认"),
    h("pre",{"aria-label":"执行时的代码",className:"overflow-auto whitespace-pre"},item.code),
    h(Outcome,{lang,result:item.result}),h(Environment,{lang,item}));
}

function useActivity(){
  const [busy,lock]=R.useState(true),[error,fail]=R.useState(""),current=R.useRef(true);
  R.useEffect(()=>{current.current=true;return ()=>{current.current=false;};},[]);
  async function act(fn){
    lock(true);fail("");
    try{await fn();}catch(e){if(current.current)fail(e.message);}finally{if(current.current)lock(false);}
  }
  return {busy,error,act};
}

function useAnalysis(lang,scope,request,act){
  const [catalog,show]=R.useState({records:[],sources:[]}),[record,setRecord]=R.useState(null);
  const [source,setSource]=R.useState(""),[version,setVersion]=R.useState(null),[code,edit]=R.useState(languages[lang].initial);
  const last=R.useRef(null);
  const api=(route,params={})=>request(lang.toLowerCase()+"-"+route,{...scope,...params});
  async function read(id){
    const item=await api("record",{intent:id});
    setRecord(item);edit(item.code);setSource(item.input.id||"");setVersion(item.input.version);
  }
  async function load(){
    const model=await api("catalog");show(model);
    if(model.records.length)await read(model.records[0].intent);
  }
  R.useEffect(()=>{act(load);},[]);
  function choose(id){
    setSource(id);setVersion(catalog.sources.find(s=>s.id===id)?.versions.at(-1)?.n??null);
  }
  async function execute(){
    const key=JSON.stringify([source,version,code]);
    if(last.current?.key!==key)last.current={key,id:crypto.randomUUID().replaceAll("-","")};
    setRecord(await api("run",{source,version,code,intent:last.current.id}));
    show(await api("catalog"));last.current=null;
  }
  return {catalog,record,source,version,choose,setVersion,read,code,edit,execute};
}

function Editor({lang,scope,request,writable,close}){
  const {busy,error,act}=useActivity(),m=useAnalysis(lang,scope,request,act);
  return h("dialog",{ref:el=>{if(el&&!el.open)el.showModal();},"aria-label":lang+" 分析",
    className:"m-auto max-h-[90vh] w-[42rem] max-w-full space-y-2 overflow-auto rounded-xl border bg-background p-4 text-sm text-foreground",
    onCancel:e=>{e.preventDefault();if(!busy)close();}},
    h("h2",{className:"font-medium"},lang+" 分析"),h("fieldset",{disabled:busy,className:"grid gap-2"},
      h(Inputs,{lang,sources:m.catalog.sources,source:m.source,version:m.version,choose:m.choose,setVersion:m.setVersion}),
      h("label",null,lang+" 代码",h("textarea",{"aria-label":lang+" 代码",value:m.code,onChange:e=>m.edit(e.target.value),rows:7,spellCheck:false,className:css+" w-full font-mono"})),
      h("p",null,languages[lang].hint+"每次运行使用独立内核。"),
      h(Actions,{lang,busy,writable,code:m.code,close,run:()=>act(m.execute)}),
      h(History,{lang,items:m.catalog.records,id:m.record?.intent,read:id=>act(()=>m.read(id))})),
    error&&h("p",{role:"alert"},error),m.record&&h(Receipt,{lang,item:m.record}));
}

function Actions({lang,busy,writable,code,close,run}){
  return h("div",{className:"flex gap-2"},h(Button,{type:"button",disabled:busy||!writable||!code.trim(),onClick:run},busy?"请稍候…":"运行 "+lang),
    h(Button,{type:"button",variant:"ghost",disabled:busy,onClick:close},"关闭"));
}

function History({lang,items,id,read}){
  if(!items.length)return null;
  return select(lang+" 运行历史",id||"",read,items.map((r,i)=>option(r.intent,"#"+(items.length-i)+" · "+r.started)));
}

export function AnalysisTool({lang,scope,request,writable}){
  const [open,show]=R.useState(false);
  return h(R.Fragment,null,h(Button,{type:"button",variant:"outline",size:"sm",onClick:()=>show(true)},lang+" 分析"),
    open&&h(Editor,{lang,scope,request,writable,close:()=>show(false)}));
}
