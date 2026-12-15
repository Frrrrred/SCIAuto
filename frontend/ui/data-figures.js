import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as Select,i as SelectTrigger,a as SelectValue,n as SelectContent,r as SelectItem} from "./select-D0WNNTAV.js";
import {t as Dialog,r as DialogContent,o as DialogHeader,s as DialogTitle} from "./dialog-BEGGaoOE.js";
import {AnalysisTool} from "./sciauto-python-analysis.js";
import {CleanStart,CleanHistory} from "./sciauto-data-clean.js";
import {SavDictionary} from "./sciauto-sav-dictionary.js";
import {useRead} from "./sciauto-use-read.js";
import {downloadFile} from "./sciauto-downloads.js";
import {archiveNotice,downloadPackage,replayVersion} from "./figure-package.js";
import {PlusSvg,ColumnsSvg,PackageZipSvg,CropBoxSvg,RestartSvg,EditPenSvg} from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const LazyVectorEdit=typeof R.lazy==="function"?R.lazy(()=>import("./sciauto-vectors.js").then(m=>({default:m.Edit}))):()=>null;
const methods={ols:"散点与线性回归","mean-sd":"分组均值 ± 样本标准差",panels:"双面板 · 观测值与残差","panel-lines":"双面板 · 曲线与图例"};
const control="rounded-xl border bg-background px-2.5 py-1.5 text-xs";

function Axis({axis,fields,spec,set}){
  const field=axis.toLowerCase(),unit=field+"Unit";
  const labelMap=new Map(fields.map(f=>[f.name,f.name+(f.label===f.name?"":" · "+f.label)]));
  return h("div",{className:"grid grid-cols-[2fr_1fr] gap-2"},
    h("div",{className:"space-y-1"},
      h("span",{className:"block text-xs text-muted-foreground"},axis+" 字段"),
      h(Select,{value:spec[field]||null,onValueChange:v=>{if(v!==null)set(field,v);}},
        h(SelectTrigger,{size:"sm","aria-label":axis+" 字段",className:"w-full rounded-xl text-xs"},
          h(SelectValue,{placeholder:"请选择"},v=>labelMap.get(v)||"请选择")),
        h(SelectContent,null,fields.map(f=>h(SelectItem,{key:f.name,value:f.name,disabled:!f.numeric},
          f.name+(f.label===f.name?"":" · "+f.label)+(f.numeric?"":" · "+(f.numericReason||"非连续数值"))))))),
    h("label",{className:"space-y-1 text-xs text-muted-foreground"},
      h("span",{className:"block"},axis+" 单位"),
      h("input",{className:control+" w-full text-foreground","aria-label":axis+" 单位",value:spec[unit],maxLength:120,onChange:e=>set(unit,e.target.value)})));
}

function RowRange({blocks,spec,set}){
  if(!blocks?.length)return null;
  const blockLabels=new Map(blocks.map(([first,last],i)=>[String(i+1),"第 "+first+"–"+last+" 行（"+(last-first+1)+" 条）"]));
  return h("div",{className:"space-y-1"},
    h("span",{className:"block text-xs text-muted-foreground"},"绘图行范围"),
    h(Select,{value:spec.rowBlock?String(spec.rowBlock):null,onValueChange:v=>{if(v!==null)set("rowBlock",Number(v));}},
      h(SelectTrigger,{size:"sm","aria-label":"绘图行范围",className:"w-full rounded-xl text-xs"},
        h(SelectValue,{placeholder:"请选择本图使用的行段"},v=>blockLabels.get(v)||"请选择本图使用的行段")),
      h(SelectContent,null,blocks.map(([first,last],i)=>h(SelectItem,{key:i,value:String(i+1)},
        "第 "+first+"–"+last+" 行（"+(last-first+1)+" 条）")))));
}

function DataOptions({meta,busy,spec,set}){
  return h("fieldset",{disabled:busy,className:"space-y-3"},
    h("p",{className:"text-xs text-muted-foreground tabular-nums"},(meta.rows==null?"行数未登记":meta.rows+" 行")+" · "+meta.fields.length+" 个字段"),
    h(RowRange,{blocks:meta.blocks,spec,set}),
    h(Axis,{axis:"X",fields:meta.fields,spec,set}),
    h(Axis,{axis:"Y",fields:meta.fields,spec,set}),
    h("div",{className:"space-y-1"},
      h("span",{className:"block text-xs text-muted-foreground"},"图形"),
      h(Select,{value:spec.method||"ols",onValueChange:v=>{if(v!==null)set("method",v);}},
        h(SelectTrigger,{size:"sm","aria-label":"图形",className:"w-full rounded-xl text-xs"},
          h(SelectValue,null,v=>methods[v]||methods.ols)),
        h(SelectContent,null,Object.entries(methods).map(([id,label])=>h(SelectItem,{key:id,value:id},label))))));
}

function canPlot(meta,spec){
  if(!meta||!spec.x||!spec.y||spec.x===spec.y)return false;
  return !meta.blocks?.length||Boolean(spec.rowBlock);
}

function DialogBody({meta,busy,error,spec,set}){
  if(meta)return h(DataOptions,{meta,busy,spec,set});
  if(!error)return h("p",{role:"status",className:"text-xs text-muted-foreground"},"正在读取字段…");
  return null;
}

function useFieldMetadata(source,scope,request){
  const [result,update]=R.useState({});
  R.useEffect(()=>{
    let current=true;
    update({});
    request("data-fields",{...scope,item:source}).then(
      meta=>{if(current)update({meta});},error=>{if(current)update({error:error.message});});
    return ()=>{current=false;};
  },[source,scope.project,scope.chat,request]);
  return result;
}

function SourceDictionary({meta,source,scope,request}){
  if(!meta||!source.path.toLowerCase().endsWith(".sav"))return null;
  const load=()=>request("data-dictionary",{...scope,item:source,checksum:meta.sha256});
  return h(SavDictionary,{key:meta.sha256,load});
}

function DataFormCard({source,scope,request,close,created,embedded}){
  const {meta,error:readError}=useFieldMetadata(source,scope,request);
  const [plotError,fail]=R.useState(""),[busy,lock]=R.useState(false);
  const [spec,change]=R.useState({x:"",y:"",xUnit:"",yUnit:"",method:"ols"});
  const error=readError||plotError,intent=R.useRef(null);
  function set(k,v){intent.current=null;change(old=>({...old,[k]:v}));}
  async function generate(){
    if(busy)return;
    lock(true);fail("");
    intent.current??=crypto.randomUUID().replaceAll("-","");
    try{
      const result=await request("data-figure",{...scope,item:source,checksum:meta.sha256,intent:intent.current,settings:spec});
      await created(result.id);
    }catch(e){fail(e.message);}finally{lock(false);}
  }
  const content=h("div",{className:"space-y-3 text-sm"},
    h("p",{className:"font-mono text-xs text-muted-foreground"},source.path),
    h(DialogBody,{meta,busy,error,spec,set}),
    h(SourceDictionary,{meta,source,scope,request}),
    meta&&!source.path.toLowerCase().endsWith(".xlsx")&&h(CleanStart,{source,scope,request,sha:meta.sha256}),
    error&&h("p",{role:"alert"},error),
    h("div",{className:"flex justify-end gap-2 pt-1"},
      h(Button,{variant:"ghost",size:"sm",disabled:busy,onClick:close},"取消"),
      h(Button,{size:"sm",disabled:busy||!canPlot(meta,spec),onClick:generate},busy?"正在绘图…":"生成可编辑图件")));
  if(embedded){
    return h("section",{"aria-label":"数据绘图",className:"rounded-2xl border bg-card/50 p-3.5"},
      h("h3",{className:"mb-1 text-sm font-medium"},"工程数据绘图"),
      content);
  }
  return h(Dialog,{open:true,onOpenChange:next=>{if(!next&&!busy)close();}},
    h(DialogContent,{"aria-label":"数据绘图",className:"max-h-[90vh] sm:max-w-md overflow-y-auto"},
      h(DialogHeader,null,h(DialogTitle,null,"数据绘图")),
      content));
}

function statistics(figure){
  const s=figure.stats;
  if(!s)return "";
  if(s.groups)return (figure.recipe?.methodVersion==="sciauto-paired-v1"?"历史统计按 13 位有效数字存档，组键可能已舍入。 ":"")+s.groups.map(g=>g.x+"：均值 "+g.mean+"，样本标准差 "+g.sd+"，n="+g.n).join("；");
  if(s.slope==null||s.intercept==null)return s.n==null?"缺少统计摘要":"n="+s.n+"，未记录回归参数";
  return "n="+s.n+"，斜率 "+s.slope+"，截距 "+s.intercept+"，R² "+(s.r2??"未定义");
}

function InlineCompareDrawer({figure,scope,request,fail}){
  const isPanel=Boolean(figure.recipe?.layout);
  const route=(isPanel?"panel":"science")+"-version";
  const [state,setState]=R.useState({head:null,compare:null,compareVer:""});
  R.useEffect(()=>{
    let active=true;
    request(route,{...scope,image:figure.id,version:null}).then(rec=>{
      if(!active)return;
      const prev=rec.versions?.length>1?rec.versions[0].version:"";
      setState(s=>({...s,head:rec,compareVer:prev}));
      if(prev){
        request(route,{...scope,image:figure.id,version:prev}).then(oldRec=>{
          if(active)setState(s=>({...s,compare:oldRec}));
        }).catch(()=>{});
      }
    }).catch(e=>{if(active)fail(e.message);});
    return ()=>{active=false;};
  },[figure.id,figure.version]);

  async function switchCompare(ver){
    setState(s=>({...s,compareVer:ver}));
    try{
      const rec=await request(route,{...scope,image:figure.id,version:ver});
      setState(s=>({...s,compare:rec}));
    }catch(e){fail(e.message);}
  }

  if(!state.head)return h("p",{className:"text-xs text-muted-foreground"},"正在载入版本谱系…");
  const versions=state.head.versions||[];
  return h("div",{"data-panel-compare":"true",className:"mt-2 space-y-2 rounded-xl border bg-background/60 p-2.5 text-xs"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("span",{className:"font-medium"},`共 ${versions.length} 个代码版本（点击右上「打开与重绘」可框选面板局部修改）`),
      versions.length>1&&h("label",{className:"flex items-center gap-1"},
        h("span",{className:"text-muted-foreground"},"对比基线"),
        h(StudioSelect,{className:control,value:state.compareVer,onChange:e=>switchCompare(e.target.value)},
          versions.map((v,i)=>h("option",{key:v.version,value:v.version},"v"+(i+1)))))),
    h("div",{className:state.compare&&state.compare.version!==state.head.version?"grid grid-cols-2 gap-2":"block"},
      state.compare&&state.compare.version!==state.head.version&&h("div",{className:"space-y-1"},
        h("p",{className:"text-[11px] text-muted-foreground"},"历史基线版本"),
        h("img",{alt:"历史基线",className:"max-w-full rounded-lg border bg-card p-1",src:"data:image/svg+xml;charset=utf-8,"+encodeURIComponent(state.compare.svg)})),
      h("div",{className:"space-y-1"},
        h("p",{className:"text-[11px] text-muted-foreground"},"当前版本"),
        h("img",{alt:"当前版本",className:"max-w-full rounded-lg border bg-card p-1",src:"data:image/svg+xml;charset=utf-8,"+encodeURIComponent(state.head.svg)}))));
}

function FigureList({figures,projectVectors,scope,request,open,fail,replay,exportBundle,checking,verified}){
  const [expandedCompare,setExpandedCompare]=R.useState({});
  const [showAllVectors,setShowAllVectors]=R.useState(false);
  const sessionIds=new Set(figures.map(f=>f.id));
  const extraVectors=(projectVectors||[]).filter(v=>!sessionIds.has(v.id));
  const visibleVectors=showAllVectors?extraVectors:extraVectors.slice(0,16);
  if(!figures.length&&!extraVectors.length){
    return h("p",{className:"rounded-2xl border border-dashed px-4 py-8 text-center text-sm text-muted-foreground"},
      "当前尚无会话图件。可在对话中让智能体运行 Python/R/draw.io 生成图表，或点击上方「选择工程数据绘图」。");
  }
  return h("div",{className:"space-y-3"},
    figures.length>0&&h("section",{"aria-label":"会话图件",className:"space-y-2 text-sm"},
      h("h3",{className:"text-xs font-medium text-muted-foreground"},"本会话统计与双面板图件"),
      h("small",{className:"text-xs text-muted-foreground"},archiveNotice),
      figures.map(f=>h("div",{key:f.id,className:"rounded-2xl border bg-card/40 p-2.5 space-y-1.5"},
        h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
          h("span",{className:"font-medium text-xs"},f.prompt),
          h("div",{className:"flex items-center gap-1"},
            h(Button,{variant:"ghost",size:"sm","aria-label":expandedCompare[f.id]?"收起对比":"版本对比",title:"对比历史版本",className:"h-7 gap-1 rounded-full px-2 text-xs",onClick:()=>setExpandedCompare(m=>({...m,[f.id]:!m[f.id]}))},h(ColumnsSvg,{className:"size-3.5"}),h("span",null,expandedCompare[f.id]?"收起":"对比")),
            h(Button,{variant:"ghost",size:"sm","aria-label":"导出 .figure 复现包",title:"导出 .figure 归档包",className:"h-7 gap-1 rounded-full px-2 text-xs",onClick:()=>exportBundle(f)},h(PackageZipSvg,{className:"size-3.5"}),h("span",null,".figure")),
            h(Button,{variant:"outline",size:"sm","aria-label":"打开与框选重绘",title:"打开矢量画布并局部框选重绘",className:"h-7 gap-1 rounded-full px-2.5 text-xs",onClick:()=>open(f.id).catch(e=>fail(e.message))},h(CropBoxSvg,{className:"size-3.5"}),h("span",null,"重绘")))),
        expandedCompare[f.id]&&h(InlineCompareDrawer,{figure:f,scope,request,fail}),
        f.stats&&h("details",{className:"text-xs text-muted-foreground"},h("summary",null,"统计与可复现校验"),
          h("p",{className:"mt-1 tabular-nums"},statistics(f)),
          h("div",{className:"mt-1.5 flex items-center gap-2"},
            h(Button,{variant:"ghost",size:"icon-sm","aria-label":"按原数据复算",title:"按原始数据重新复算验证",className:"size-7 rounded-full p-0",disabled:!!checking,onClick:()=>replay(f)},h(RestartSvg,{className:"size-3.5"})),
            verified[f.id]&&verified[f.id].version===f.version&&h("span",{role:"status",className:"font-mono text-[11px] tabular-nums"},"复算一致 · "+verified[f.id].svgSha256.slice(0,8))))))),
    extraVectors.length>0&&h("section",{"aria-label":"工程矢量图库",className:"space-y-2 text-sm"},
      h("h3",{className:"text-xs font-medium text-muted-foreground"},"工程矢量图库（含智能体产出 SVG 与 draw.io 流程图）"),
      visibleVectors.map(v=>h("div",{key:v.id,className:"flex items-center justify-between gap-2 rounded-2xl border bg-card/30 px-3 py-2"},
        h("span",{className:"truncate text-xs"},v.prompt),
        h(Button,{variant:"ghost",size:"icon-sm","aria-label":"编辑 SVG",title:"打开并编辑 SVG",className:"size-7 shrink-0 rounded-full p-0",onClick:()=>open(v.id).catch(e=>fail(e.message))},h(EditPenSvg,{className:"size-3.5"})))),
      extraVectors.length>16&&h(Button,{type:"button",variant:"ghost",size:"sm",onClick:()=>setShowAllVectors(v=>!v),className:"w-full text-xs text-muted-foreground"},showAllVectors?"收起矢量图库":`展开全部 ${extraVectors.length} 项矢量图`)));
}

export function DataFigures({session,item,clear,onPickData,request,update,writable,embedded=false,intent=null}){
  const [image,edit]=R.useState(null),[error,fail]=R.useState("");
  const [checking,check]=R.useState(""),[verified,show]=R.useState({});
  const scope={project:session.project,chat:session.id};
  const vectorsState=useRead(request,"vectors",embedded?{project:scope.project}:null,session.messages?.length||0);
  async function open(id){edit(await request("vector",{project:scope.project,image:id}));}
  R.useEffect(()=>{
    const figId=intent?.figureId||intent?.figure;
    if(embedded&&figId)open(figId).catch(e=>fail(e.message));
  },[intent?.seq]);
  async function save(svg){
    edit({...image,...await request("save-vector",{project:scope.project,image:image.id,version:image.version,svg})});
    update(await request("conversation",scope));
  }
  async function created(id){update(await request("conversation",scope));await open(id);clear?.();}
  async function replay({id,version,recipe}){
    check(id);fail("");
    show(old=>({...old,[id]:null}));
    try{
      const result=await replayVersion(recipe?.layout?"panel":"science",{...scope,image:id,version},request);
      show(old=>({...old,[id]:result}));
    }catch(e){fail(e.message);}finally{check("");}
  }
  async function exportBundle({id,version}){
    fail("");
    try{
      await downloadPackage({...scope,image:id,version},request,downloadFile);
    }catch(e){fail(e.message);}
  }
  const figures=session.dataFigures||[];
  return h("div",{"data-embedded":embedded?"true":"false",className:"space-y-3"},
    embedded&&writable&&onPickData&&h("div",{className:"flex items-center justify-between gap-2"},
      h("span",{className:"text-xs text-muted-foreground"},"支持统计绘图、双面板框选代码重绘、版本对比与 .figure 归档"),
      h(Button,{type:"button",size:"sm",variant:"outline","aria-label":"选择工程数据绘图",title:"从工程数据表创建统计图件",className:"h-7 shrink-0 gap-1 rounded-full px-2.5 text-xs",onClick:onPickData},h(PlusSvg,{className:"size-3.5"}),h("span",null,"绘图"))),
    !embedded&&h(CleanHistory,{key:session.id,scope,request}),
    !embedded&&["Python","R"].map(lang=>h(AnalysisTool,{key:lang+session.id,lang,scope,request,writable})),
    item&&h(DataFormCard,{key:item.ticket||item.path,source:item,scope,request,close:clear,created,embedded}),
    h(FigureList,{figures,projectVectors:vectorsState.data?.items,scope,request,open,fail,replay,exportBundle,checking,verified}),
    error&&h("p",{role:"alert"},error),
    image&&(R.Suspense?h(R.Suspense,{fallback:null},h(LazyVectorEdit,{key:image.id,image,project:scope.project,request,write:writable,onSave:save,onOpenChange:openState=>{if(!openState)edit(null);}})):h(LazyVectorEdit,{key:image.id,image,project:scope.project,request,write:writable,onSave:save,onOpenChange:openState=>{if(!openState)edit(null);}})));
}
export {DataFigures as DataFiguresPanel};
