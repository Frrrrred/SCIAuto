import {t as nt} from "./FolderOpenIcon-CdS9YTFE.js";
import {t as B} from "./ArrowRight01Icon-CpyfVR64.js";
import {useRead} from "./sciauto-use-read.js";
import {n as react, t as jsx} from "./sciauto-jsx-runtime.js";
import {n as h, r as g, t as _} from "./sciauto-button-primitive.js";
import {t as N} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Me} from "./ArrowLeft02Icon-DeqCY5wv.js";
import {t as ot} from "./Settings02Icon-D8RoMkGT.js";
import {i as j, n as Te, t as M} from "./tooltip-uef2cZUf.js";
import {t} from "./runtime-CyHsNJvg.js";
import {r as xt, t as St} from "./data-bbU5YJBR.js";
import {t as lt} from "./common_cancel-B5zagg4c.js";
import {i as U, n as Tt, r as W, s as Et, t as Dt} from "./dialog-BEGGaoOE.js";

const G = react(), K = jsx();
const E = () => "项目信息";
const SessionList = G.createContext(null);
function Pv({project}) { return G.useContext(SessionList)(project); }
const c = {"SCIAuto-1.5-lithium":"Lithium 1.5","SCIAuto-1.5-silicon":"Silicon 1.5","SCIAuto-1.5-titanium":"Titanium 1.5"};
function oe({to,onClick,...props}) {
  return K.jsx("a",{...props,href:to,onClick:event=>{
    event.preventDefault();
    onClick?.(event);
    history.pushState(null,"",to);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }});
}
const HostContext=G.createContext(null);
const LazyAgentDialog=typeof G.lazy==="function"?G.lazy(()=>import("./sciauto-agent.js").then(m=>({default:m.AgentDialog}))):()=>null;
function D({open,onOpenChange,section}){
  const model=G.useContext(HostContext);
  if(!open)return null;
  const node=K.jsx(LazyAgentDialog,{model,initialSection:section,close:()=>onOpenChange(false)});
  return G.Suspense?K.jsx(G.Suspense,{fallback:null,children:node}):node;
}
/* ORIGINAL_PROJECT_CARDS */
function ProjectOverview({project}){
  const model=G.useContext(HostContext), id=project.id;
  const [revision,reload]=G.useReducer(x=>x+1,0);
  const lastFocusAt=G.useRef(Date.now());
  G.useEffect(()=>{
    const onFocus=()=>{if(Date.now()-lastFocusAt.current>=15000){lastFocusAt.current=Date.now();reload();}};
    const onSync=()=>{lastFocusAt.current=Date.now();reload();};
    window.addEventListener("focus",onFocus);
    window.addEventListener("sciauto-settings-closed",onSync);
    window.addEventListener("sciauto-context-updated",onSync);
    return ()=>{
      window.removeEventListener("focus",onFocus);
      window.removeEventListener("sciauto-settings-closed",onSync);
      window.removeEventListener("sciauto-context-updated",onSync);
    };
  },[]);
  const read=(action,args)=>useRead(model.request,action,{project:id,...args},revision);
  const instruction=read("project-instructions"),members=read("members",{path:""}),memory=read("memories"),agents=read("subagents"),connectors=read("connectors");
  const rail=read("lab-resources",{op:"r14-context-rail",args:{action:"snapshot",chat:""}});
  const el=G.createElement,open=section=>model.settings(project,section);
  const [expandedLists,setExpandedLists]=G.useState({});
  const listing=(rows,label,activate,listKey="items")=>rows?.length?el("div",{className:"space-y-1"},
    el("ul",{className:"space-y-1"},(expandedLists[listKey]?rows:rows.slice(0,5)).map(row=>
      el("li",{key:row.path||row.filename||row.name},el("button",{className:"block max-w-full truncate text-sm hover:underline",onClick:()=>activate(row)},label(row))))),
    rows.length>5&&el("button",{type:"button",className:"text-xs text-muted-foreground underline hover:text-foreground",onClick:()=>setExpandedLists(m=>({...m,[listKey]:!m[listKey]}))},expandedLists[listKey]?"收起":`展开全部 ${rows.length} 项`)):null;
  function card(title,icon,state,section,content,empty){
    const action=section&&el(zv,{label:"查看",onClick:()=>open(section)});
    return el(Lv,{title,icon,action},el("div",{className:"text-sm text-muted-foreground"},state.error||(state.isPending?"正在读取…":content||empty)));
  }
  const activePkgs=rail.data?.plan?.activeHarnessPackages||[];
  const fabEntries=rail.data?.memory?.fabric?.entries||[];
  const pendingMem=fabEntries.filter(e=>e.review_state==="proposed").length;
  const hitCount=rail.data?.persona?.hits?.length||0;
  const builtinCount=rail.data?.agents?.builtinProfiles?.length||0;
  const personaBody=(instruction.data?.content||hitCount>0)&&el("div",{className:"space-y-1.5"},
    hitCount>0&&el("p",{className:"text-xs text-foreground/85"},`生效指令链 · ${hitCount} 层（主机/工程/子目录）`),
    instruction.data?.content?el("p",{className:"line-clamp-3 whitespace-pre-line text-xs"},instruction.data.content):el("p",{className:"text-xs"},"尚未编写 SCIAUTO.md 工程指令"));
  const planFilesBody=el("div",{className:"space-y-2"},
    el("p",{className:"text-xs text-foreground/85"},`正式契约 ${activePkgs.length} 份 · 会话任务 ${project.chats?.length||0} 项`),
    activePkgs.slice(0,2).map(pkg=>el("div",{key:pkg.taskId,className:"truncate rounded-lg border border-border/60 bg-background/60 px-2 py-1 text-xs font-mono text-foreground/90"},`${pkg.taskId} · ${pkg.approved?"已审批":"待审阅"}`)),
    listing(members.data?.items,row=>row.name,row=>model.member(project,row.path),"members")||el("p",{className:"text-xs"},"工程目录暂无文件"));
  const memBody=(memory.data?.entries?.length||pendingMem>0)&&el("div",{className:"space-y-1.5"},
    pendingMem>0&&el("p",{className:"text-xs font-medium text-foreground"},`待审提案 ${pendingMem} 条 · 进入会话右侧栏可一键核准`),
    listing(memory.data?.entries,row=>row.title,()=>open("memory"),"memories"));
  return el("aside",{"aria-label":"工程概览",className:"w-80 shrink-0 overflow-y-auto scroll-fade-y py-3 pr-4 @max-2xl:hidden"},
    el("div",{className:"flex flex-col gap-3"},
      card("人格与指令",ot,instruction,"instructions",personaBody,"尚未编写项目指令"),
      card("计划与文件",nt,members,null,planFilesBody,"暂无契约计划与工程文件"),
      card("记忆",nt,memory,"memory",memBody,"暂无项目记忆"),
      card("智能体与能力",ot,agents,"subagents",el("div",null,
        el("button",{onClick:()=>open("subagents")},`专职智能体 · ${(agents.data?.items.length??0)+builtinCount}`),
        el("button",{className:"ml-3",onClick:()=>open("mcp")},connectors.error||("连接器 · "+(connectors.data?.items.length??"…")))),"")));
}
/* ORIGINAL_HANDOFF */

/* ORIGINAL_STARTERS */

export function Workbench({model, project:F, composer:Fe, sessions, info, pickFolder, insertPrompt}) {
  return K.jsx(HostContext.Provider,{value:model,children:K.jsx(SessionList.Provider, {value:sessions, children:K.jsx(Home, {F, Fe, info, pickFolder, insertPrompt})})});
}

function Home({F, Fe, info:Ee, pickFolder:M, insertPrompt}) {
  const [O,ye]=G.useState(null), [be,xe]=G.useState(null);
  const e=F, L=null, _=null, D={current:{insertText:insertPrompt}}, P=true, z=false, A=null;
  /* ORIGINAL_HOME */

function Mv({project:e, host:t, composer:n}) {
  const i = () => window.dispatchEvent(new Event("sciauto-project-info"));
  /* ORIGINAL_PROJECT */
