import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {r as L,t as R} from "./sciauto-button-primitive.js";
import {t as Rr} from "./textarea-f9WIZiKA.js";
import {t as U} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Tn} from "./Refresh04Icon-Dz62yKRq.js";
import {t as Cr} from "./spinner-B9rM7y48.js";
import {InstructionEditor,protectDraft,quitWithDrafts,enableEditing} from "./sciauto-instruction-editor.js";
import {HostMigration} from "./sciauto-migration.js";

const Z=react(),Q=jsx(),h=Z.createElement;
const Tw=()=>"智能体在这台主机上的性格、习惯与长期须知。";
const Iw=()=>"写下智能体的称呼、行事风格与长期须知，比如输出语言、交付格式、引用格式、时区";
const zn=()=>"刷新",ET=()=>"加载失败，稍后重试";
const editors=new WeakMap(),trackedEditors=new Set();
let unloadGuardInstalled=false;
function ensureUnloadGuard(){
  if(unloadGuardInstalled||typeof window==="undefined")return;
  unloadGuardInstalled=true;
  window.addEventListener("beforeunload",event=>{
    for(const ed of trackedEditors){
      if(ed.dirty()||ed.saving){event.preventDefault();event.returnValue="";return;}
    }
  });
}
function instructionAdapter(request,project,chat){
  if(!project)return async(action,args)=>{
    const res=await request(action,args);
    if(action!=="agent-file"&&typeof window!=="undefined")window.dispatchEvent(new Event("sciauto-context-updated"));
    return res;
  };
  const type=chat?"chat-instructions":"project-instructions";
  const location=chat?{project,chat}:{project};
  return async(action,args)=>{
    const isRead=action==="agent-file";
    const res=await request(isRead?type:"save-"+type,{...location,...args});
    if(!isRead&&typeof window!=="undefined")window.dispatchEvent(new Event("sciauto-context-updated"));
    return res;
  };
}
export function forWindow(request,project,chat){
  const key=chat?project+"/"+chat:project;
  if(!editors.has(request))editors.set(request,new Map());
  const scope=editors.get(request);
  if(!scope.has(key)){
    const editor=new InstructionEditor(instructionAdapter(request,project,chat));
    protectDraft(editor,navigator.locks);
    scope.set(key,editor);
    trackedEditors.add(editor);
    ensureUnloadGuard();
  }
  return scope.get(key);
}
export function flushInstructions(request,project,chat){
  const scope=editors.get(request);
  const keys=new Set([null,project]);
  if(chat)keys.add(project+"/"+chat);
  return Promise.all([...keys].map(id=>scope?.get(id)?.beforeSend()));
}
export function quitFromWindow(request){
  return quitWithDrafts(editors.get(request)||new Map(),navigator.locks,()=>request("quit"));
}
function Notice({state,editor}){
  if(!state.error)return null;
  return h("div",{role:"alert",className:"flex items-center gap-2 text-sm text-destructive"},state.error,
    state.conflict&&h(R,{size:"sm",variant:"outline",disabled:state.busy,onClick:()=>editor.reloadDisk()},"载入磁盘版本"));
}
/* ORIGINAL_COMPONENTS */
export function ChatInstructions({request,project,chat,close}){
  return h("dialog",{"aria-label":"会话指令",ref:node=>{if(node&&!node.open)node.showModal()},
    className:"m-auto w-[min(38rem,90vw)] rounded-2xl border bg-background p-5 text-foreground",onCancel:close},
    h("div",{className:"mb-3 flex items-center justify-between"},h("h2",null,"会话指令"),
      h(R,{type:"button",variant:"ghost",size:"sm",onClick:close,"aria-label":"关闭会话指令"},"×")),
    h(AgentInstructions,{request,project,chat}));
}

function ActiveRulesInspector({request,project,chat}){
  const [result,setResult]=Z.useState(null);
  const [samplePath,setSamplePath]=Z.useState("");
  const [rev,retry]=Z.useReducer(n=>n+1,0);
  const key=JSON.stringify([project,chat,samplePath,rev]);
  Z.useEffect(()=>{
    if(!project||!request)return;
    let active=true;
    request("lab-resources",{project,op:"r12-rules-inspect",args:{chat,targetPaths:samplePath?[samplePath]:[],prompt:""}})
      .then(data=>{if(active)setResult({key,data});})
      .catch(e=>{if(active)setResult({key,error:e.message||"检查规则失败"});});
    return ()=>{active=false;};
  },[request,project,chat,samplePath,rev]);
  if(!project)return null;
  const state=result?.key===key?result:null,data=state?.data;
  const {hits=[],externalCandidates=[]}=data||{};
  return h("details",{"aria-label":"生效规则链检查器",className:"mt-3 rounded-xl border border-border/60 bg-muted/20 px-3 py-2.5 text-xs"},
    h("summary",{className:"cursor-pointer select-none font-medium text-foreground/90"},data?`生效指令与渐进规则链（命中 ${hits.length} 层）`:"生效指令与渐进规则链"),
    h("div",{className:"mt-2.5 space-y-2"},
      h("label",{className:"flex items-center gap-2 text-[11px] text-muted-foreground"},"模拟路径匹配",
        h("input",{value:samplePath,onChange:e=>setSamplePath(e.target.value),className:"flex-1 rounded-lg border bg-background px-2.5 py-1 text-xs text-foreground"})),
      !data&&h("p",{role:state?.error?"alert":"status"},state?.error||"正在检查规则…",state?.error&&h("button",{type:"button",onClick:retry},"重试")),
      data?.sentHits?.length>0&&h("p",{className:"text-[11px] text-muted-foreground"},"最近发送已注入 · "+data.sentHits.map(x=>x.path||x.scope).join("、")),
      hits.length>0&&h("ul",{className:"space-y-1"},
        hits.map((it,idx)=>h("li",{key:idx,className:"flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/50 bg-background/80 px-2.5 py-1.5"},
          h("span",{className:"text-foreground/90"},`${it.scope} · ${it.path}（${it.trigger}: ${it.triggerReason}）`),
          h("code",{className:"font-mono text-[10px] text-muted-foreground"},String(it.sha256||"").slice(0,10))))),
      externalCandidates.length>0&&h("div",{className:"space-y-1.5 border-t border-border/50 pt-2"},
        h("strong",{className:"font-medium text-foreground/90"},"同目录外部智能体规则（只读识别）"),
        externalCandidates.map(c=>h("div",{key:c.filename,className:"rounded-lg border border-border/50 bg-background/60 p-2 text-[11px]"},
          h("div",{className:"font-mono text-foreground/85"},`${c.filename} (${c.ecosystem} · ${c.status === "too_large" ? "超过 64 KiB" : c.status === "unavailable" ? "无法安全读取" : `${c.bytes} B`})`),
          typeof c.preview === "string" && h("pre",{className:"mt-1 max-h-20 overflow-auto whitespace-pre-wrap text-muted-foreground"},c.preview))))));
}

function BaseAgentInstructions({request,project=null,chat=null}){
  const editor=forWindow(request,project,chat);
  const state=Z.useSyncExternalStore(editor.subscribe,()=>editor.state);
  const [writable,setWritable]=Z.useState(false);
  Z.useEffect(()=>{
    setWritable(false);
    const leave=enableEditing(navigator.locks,()=>setWritable(true));
    editor.refresh();
    return ()=>{editor.flush();leave();};
  },[editor]);
  const l={query:{data:state.data,isPending:!state.data&&!state.error,isError:!state.data&&!!state.error},
    value:state.text,change:value=>editor.change(value),flush:()=>editor.flush(),refresh:()=>editor.refresh(),busy:state.busy};
  /* ORIGINAL_PANEL */
}

export function AgentInstructions(props){
  return h("div",{className:"flex flex-col"},
    h(BaseAgentInstructions,props),
    props.project&&h(ActiveRulesInspector,{request:props.request,project:props.project,chat:props.chat}));
}
