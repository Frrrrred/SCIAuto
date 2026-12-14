import {downloadClick,decodeBase64Bytes} from "./sciauto-downloads.js";
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import PdfViewer from "./sciauto-host-pdf.js";
import {GitForkSvg} from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const labels={source:"保存文稿",file:"编辑工程文件",snapshot:"保存工作区快照",build:"编译文稿"};
const action=(text,onClick,disabled=false)=>h(Button,{type:"button",variant:"outline",size:"sm",onClick,disabled},text);
function useRead(load){
  const [reply,set]=R.useState({});
  R.useEffect(()=>{
    let active=true;
    load().then(data=>{if(active)set({load,data});},e=>{if(active)set({load,error:e.message});});
    return ()=>{active=false;};
  },[load]);
  return reply.load===load?reply:{};
}
function BlobView({data,name,pdf=false}){
  const blob=R.useMemo(()=>new Blob([decodeBase64Bytes(data)],{type:pdf?"application/pdf":"application/octet-stream"}),[data,pdf]);
  const [link,set]=R.useState(null);
  R.useEffect(()=>{const next=URL.createObjectURL(blob);set({blob,url:next});return ()=>URL.revokeObjectURL(next);},[blob]);
  return h(R.Fragment,null,h("a",{href:link?.blob===blob?link.url:undefined,download:name,className:"underline",onClick:e=>downloadClick(e,name,blob)},pdf?"下载本次 PDF":"下载文件"),
    pdf&&h("div",{"aria-label":"回放 PDF",style:{height:"42vh"}},h(PdfViewer,{source:blob})));
}
function Build({build,title}){
  if(build.pending)return h("p",{role:"status"},"尚无本次编译的完成回执");
  if(!build.ok)return h("p",{role:"status"},"编译失败 · "+[build.error?.file,build.error?.line,build.error?.message].filter(Boolean).join(" · "));
  return h(BlobView,{data:build.pdf,name:title.replaceAll(" · ","-")+".pdf",pdf:true});
}
function FileContent({file}){
  if(file.text!==undefined)return h("pre",{"aria-label":"历史正文",className:"max-h-60 overflow-auto whitespace-pre-wrap"},file.text);
  if(file.data!==undefined)return h(BlobView,{data:file.data,name:file.path.split("/").pop()});
  return h("p",null,({binary:"二进制文件",large:"超出正文预览上限",missing:"该版本没有此文件",special:"特殊 Git 对象",directory:"目录"})[file.kind]);
}
function Artifacts({data,title}){
  const [index,select]=R.useState(0),file=data.files[index];
  return h(R.Fragment,null,data.status&&h("p",{role:"status"},data.status==="done"?"文件已保存":"保存待核对"),
    file&&h("section",null,h("label",null,"文件版本 ",h(StudioSelect,{"aria-label":"回放文件",value:index,onChange:e=>select(Number(e.target.value))},
      data.files.map((f,i)=>h("option",{key:i,value:i},f.path)))),h("code",{className:"block break-all","data-version-sha":true},file.sha||file.oid),
      h(FileContent,{file})),data.build&&h(Build,{build:data.build,title}));
}
function EventDialog({row,read,close}){
  const load=R.useCallback(()=>read(row.id),[read,row.id]),{data,error}=useRead(load);
  return h("dialog",{ref:n=>{if(n&&!n.open)n.showModal();},"aria-label":"编辑操作详情",onCancel:close,
    className:"m-auto max-h-[90vh] w-[80vw] space-y-2 overflow-auto rounded-xl border bg-background p-4 text-foreground"},
    h("header",{className:"flex items-center justify-between"},h("h2",null,labels[row.action]+" · "+row.label),action("关闭回放",close)),
    error&&h("p",{role:"alert"},error),data&&h(Artifacts,{data,title:row.label}));
}
function Timeline({api,id,refresh}){
  const load=R.useCallback(()=>api("round-events",{round:id}),[api,id,refresh]);
  const read=R.useCallback(event=>api("round-read",{round:id,event}),[api,id]);
  const {data,error}=useRead(load),[row,open]=R.useState(null);
  return h("section",{"aria-label":"本轮操作"},error&&h("p",{role:"alert"},error),
    data?.length===0&&h("p",null,"本轮暂无操作"),h("ol",null,data?.map(e=>h("li",{key:e.id,"data-round-event":e.id,"data-action":e.action},
      action(labels[e.action]+" · "+e.label,()=>open(e))))),row&&h(EventDialog,{key:row.id,row,read,close:()=>open(null)}));
}
function Rows({data,id,select}){
  return h("label",null,"编辑轮次 ",h(StudioSelect,{"aria-label":"编辑轮次",value:id,onChange:e=>select(e.target.value)},
    data.map((r,i)=>h("option",{key:r.id,value:r.id},"第 "+(i+1)+" 轮 · "+(r.closed?"已结束":"记录中")+" · "+r.started+" UTC"))));
}
function useCommand(api,done){
  const [busy,lock]=R.useState(false),[error,fail]=R.useState(""),intent=R.useRef(null);
  async function change(active){
    lock(true);fail("");
    if(!intent.current)intent.current=crypto.randomUUID().replaceAll("-","");
    try{
      const result=await api(active?"round-end":"round-start",{round:active?.id||intent.current});
      intent.current=null;done(result.id);
    }catch(e){fail(e.message);}
    finally{lock(false);}
  }
  return {busy,error,change};
}
function Controls({active,id,command,refresh,writable}){
  const wrongRound=active&&id!==active.id;
  return h("div",{className:"flex gap-2"},writable&&action(active?"结束本轮编辑":"开始记录本轮编辑",
    ()=>command.change(active),command.busy||wrongRound),action("刷新记录",refresh,command.busy));
}
function HistoryBody({rows,selected,select,command,refresh,writable,api,rev}){
  const id=selected||rows.at(-1)?.id;
  return h(R.Fragment,null,h(Controls,{active:rows.find(r=>!r.closed),id,command,refresh,writable}),
    id?h(R.Fragment,null,h(Rows,{data:rows,id,select}),h(Timeline,{key:id,api,id,refresh:rev})):h("p",null,"当前会话尚无已记录的编辑轮次"));
}
function SessionHistory({api,writable}){
  const [rev,bump]=R.useState(0),[selected,select]=R.useState("");
  const refresh=()=>bump(v=>v+1);
  const command=useCommand(api,id=>{select(id);refresh();});
  const load=R.useCallback(()=>api("round-list",{}),[api,rev]),reply=useRead(load);
  const error=command.error||reply.error;
  return h("div",{className:"space-y-2 rounded border p-2"},error&&h("p",{role:"alert"},error),
    reply.data?h(HistoryBody,{rows:reply.data,selected,select,command,refresh,writable,api,rev}):
    reply.error&&action("刷新记录",refresh));
}

export function ExplorationForkTree({project,chat,request}){
  const load=R.useCallback(()=>request("lab-resources",{project,op:"r12-rewind-list",args:{chat,summaryOnly:true}}),[project,chat,request]);
  const reply=useRead(load);
  const forks=reply.data?.forks;
  return h("section",{"aria-label":"探索分叉审计账本","data-fork-history":"true",className:"mt-2 space-y-1.5 rounded-xl border bg-card/40 p-2.5 text-xs"},
    h("div",{className:"flex items-center gap-1.5 font-medium"},h(GitForkSvg,{className:"size-3.5 text-sky-400"}),"探索分叉账本（防 p-Hacking 留痕）"),
    reply.error ? h("p",{role:"alert"},reply.error) :
    !reply.data ? h("p",{role:"status"},"正在读取分支…") :
    !Array.isArray(forks) ? h("p",{role:"alert"},"分支回执不完整") :
    forks.length===0
      ?h("p",{className:"text-muted-foreground"},"当前会话还没有可见的回退分支。")
      :h("ul",{className:"space-y-1"},forks.map(f=>h("li",{key:f.id,className:"rounded border bg-background/70 px-2 py-1"},
          h("code",{className:"font-mono text-[11px]"},`${f.id} · ${f.mode} → ${f.targetCheckpointId}`),
          h("p",{className:"text-muted-foreground"},f.reason)))));
}

export function EditRounds({project,chat,request,writable}){
  const [expanded,set]=R.useState(false);
  const api=R.useCallback((op,args)=>request(op,{project,chat,...args}),[request,project,chat]);
  return h("details",{"aria-label":"编辑操作回放",className:"text-sm",onToggle:e=>set(e.currentTarget.open)},
    h("summary",{className:"cursor-pointer"},"编辑操作回放与探索分叉"),expanded&&h(R.Fragment,null,
      h(SessionHistory,{api,writable}),
      h(ExplorationForkTree,{project,chat,request})));
}
