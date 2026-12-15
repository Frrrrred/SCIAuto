// Project file tickets and data checksums bind a chart to the selected table.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { makeIntent } from "../api/rpc-client.js";
import { usePreviewJob } from "../components/pdf-preview.js";
import { MemberPicker } from "../../ui/member-picker.js";
import { StudioSelect } from "../../ui/studio-primitives.js";
import { SavDictionary } from "../../ui/sav-dictionary.js";

const React=react(), h=React.createElement;
const methods=[["ols","散点与线性回归"],["mean-sd","分组均值 ± 样本标准差"]];
const blank=()=>({x:"",y:"",xUnit:"",yUnit:"",method:"ols"});

function checkFields(meta,source) {
  if (meta?.path!==source.path || !/^[a-f0-9]{64}$/.test(meta?.sha256) || !Array.isArray(meta.fields) ||
      !meta.fields.every(f=>typeof f?.name==="string" && f.name)) throw Error("字段信息与所选文件不符，请重新选择。");
  if (meta.fields.filter(f=>f.numeric===true).length<2) throw Error("绘图需要至少两个数值字段。");
  return meta;
}

function ChartFields({meta,spec,change,disabled}) {
  function select(label,value,options,set) {
    return h("div",{className:"min-w-0 space-y-1"},
      h("span",{className:"text-muted-foreground"},label),
      h(StudioSelect,{"aria-label":label,className:"w-full min-w-0 text-xs",disabled,value,options,
        onChange:e=>set(e.target.value)}));
  }
  function axis(key) {
    const name=key.toUpperCase(), unit=key+"Unit";
    const columns=meta.fields.map(f=>[f.name,
      f.name+(f.label && f.label!==f.name?" · "+f.label:"")+(f.numeric?"":" · "+(f.numericReason || "非数值")),
      !f.numeric || f.name===spec[key==="x"?"y":"x"]]);
    return h("div",{className:"flex min-w-0 items-end gap-2"},
      h("div",{className:"min-w-0 flex-1"},select(name+" 字段",spec[key],columns,v=>change(key,v))),
      h("input",{className:"w-20 min-w-0 text-xs","aria-label":name+" 单位",placeholder:"单位",maxLength:120,
        disabled,value:spec[unit],onChange:e=>change(unit,e.target.value)}));
  }
  return h("div",{className:"grid gap-3 md:grid-cols-3"},
    axis("x"),axis("y"),select("图形",spec.method,methods,v=>change("method",v)),
    !!meta.blocks?.length && select("绘图行范围",spec.rowBlock || "",
      meta.blocks.map(([first,last],i)=>[String(i+1),"第 "+first+"–"+last+" 行"]),v=>change("rowBlock",Number(v))));
}

function ChartForm({project,chat,request,gallery}) {
  const [open,toggle]=React.useState(false);
  const [state,set]=React.useState({});
  const [spec,update]=React.useState(blank);
  const attempt=React.useRef(null);
  const jobs=usePreviewJob(request);
  const {source,meta,busy,error}=state;
  const live=React.useRef(true);
  React.useLayoutEffect(()=>()=>{live.current=false;},[]);
  const submitted=state.submitted && attempt.current;
  const saved=submitted && gallery.items.some(item=>item.isVector && item.id===state.submitted);
  const scope={project:project.id,chat};
  function choose(item) {
    if (!live.current || busy) return;
    toggle(false);
    attempt.current=null;
    update(blank());
    jobs.run(async send=>{
      set({source:item,busy:true});
      const data=await send("data-fields",{...scope,item});
      set({source:item,meta:checkFields(data,item)});
    },err=>set({source:item,error:err.message}));
  }
  function change(key,value) {
    attempt.current=null;
    update(prev=>({...prev,[key]:value}));
  }
  const numeric=name=>meta?.fields.some(f=>f.name===name && f.numeric===true);
  const ready=numeric(spec.x) && numeric(spec.y) && spec.x!==spec.y && (!meta.blocks?.length || spec.rowBlock);
  function generate() {
    if (!live.current || busy || !ready || submitted) return;
    attempt.current??=makeIntent();
    jobs.run(async send=>{
      set({source,meta,busy:true});
      const result=await send("data-figure",{...scope,item:source,checksum:meta.sha256,intent:attempt.current,settings:spec});
      if (!result?.id || result.ok===false) throw Error(result?.error || "未收到有效图件回执，请重试。");
      gallery.select(result.id);
      gallery.reload();
      set({source,meta,submitted:result.id});
    },err=>set({source,meta,error:err.message}));
  }
  return h("section",{className:"sciauto-rail-card space-y-3","aria-label":"工程数据绘图"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h(Button,{size:"sm",variant:"outline",disabled:!!busy,onClick:()=>toggle(true)},"选择数据文件"),
      h("span",{className:"min-w-0 truncate",title:source?.path},source?.path || "CSV、XLSX 或 SAV"),
      meta && h("span",{className:"text-muted-foreground"},(meta.rows!=null?meta.rows+" 行 · ":"")+meta.fields.length+" 个字段"),
      busy && !meta && h("span",{role:"status"},"正在读取字段…")),
    open && h(MemberPicker,{projects:[project],project,request,mode:"data",onData:choose,close:()=>toggle(false)}),
    error && h("p",{role:"alert",className:"sciauto-banner-error"},error),
    meta && h(ChartFields,{spec,meta,change,disabled:!!busy}),
    meta && /\.sav$/i.test(source.path) && h(SavDictionary,{key:meta.sha256,load:()=>request("data-dictionary",
      {...scope,item:source,checksum:meta.sha256})}),
    meta && h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("span",{role:"status",className:"text-muted-foreground"},
        submitted ? saved ? "已存入工程图库" : gallery.loading ? "正在刷新图库…" : "尚未在图库中找到生成的图件，请刷新图库。"
        : ready ? "使用所选数据生成图件，无需调用模型。" : "请选择两个不同的数值字段。单位可留空。"),
      h(Button,{size:"sm",disabled:!ready || !!busy || !!submitted,onClick:generate},
        busy?"正在绘图…":"生成可编辑图件")));
}

export function DataPlot(props) {
  if (!props.project?.id || !props.chat || !props.request || !props.writable)
    return h("p",{role:"status"},"请在有写入权限的工程会话中绘图。");
  return h(ChartForm,props);
}

const notices={
  current:"源文件与图件数据一致",changed:"源文件已变化，当前图件和复现包使用归档数据。",
  deferred:"源文件较大，尚未核对。图件使用归档数据。",unavailable:"无法核对源文件。图件使用归档数据。"
};

export function ChartSource({data}) {
  if (!data) return null;
  const stats=data.stats;
  const summary=stats?.groups ? "分组数 "+stats.groups.length+" · n = "+stats.n
    : stats?.slope!=null ? "n = "+stats.n+" · 斜率 "+stats.slope+" · 截距 "+stats.intercept+" · R² "+(stats.r2??"未定义") : "";
  const changed=data.status==="changed";
  return h("div",{className:"flex flex-wrap items-center gap-2 text-xs"},
    h("span",{className:"min-w-0 truncate font-mono",title:data.sha256},data.path),
    h("span",{role:changed?"alert":"status",className:changed?"sciauto-banner-error":"text-muted-foreground"},
      notices[data.status] || notices.unavailable),
    data.upstream?.status==="changed" && h("span",{role:"alert",className:"sciauto-banner-error"},
      "上游流程 "+data.upstream.workflowId+" 的输入或输出已变化，图件待复核。"),
    data.upstream?.status==="unverified" && h("span",{role:"status"},"上游流程尚未核实，请在流程中核对关联成果。"),
    summary && h("span",{className:"tabular-nums"},"归档统计 · "+summary));
}
