import {QuotaObservation} from "./sciauto-quota-observation.js";
import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as b,r as y} from "./sciauto-button-primitive.js";
import {t as D} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Ne} from "./FolderOpenIcon-CdS9YTFE.js";
import {t as H} from "./ArrowRight01Icon-CpyfVR64.js";
import {t as ke} from "./ArrowUpRight01Icon-C9pA22LI.js";
import {t as et} from "./Loading03Icon-BcN5iSGp.js";
import {d as Qe,o as $e} from "./sidebar-dwq0w3K0.js";
import {HostMenu as ve,HostTrigger as ye,HostPopup as Ce,HostItem as U,OverflowTitle as we} from "./sciauto-file-tabs.js";
import {t as File} from "./CheckListIcon-BvuMuQeM.js";
import {t as Glyph} from "./sciauto-command.js";
import {terminalIcon,fileIcon as qe,folderIcon as Je,FileGlyph as Ke} from "./sciauto-host-icons.js";
import {GaugeMeterSvg} from "./sciauto-icons.js";
const Q=react(),$=jsx(),h=Q.createElement,Z=$,I=y;
const zv=()=>"分栏文件浏览：方向键导航，打字按名称跳转",Xv=({index})=>"第 "+index+" 栏",Oy=()=>"重试";
const A=({count})=>count+" 个任务",me=({detail})=>h("span",{className:"pl-5 text-xs text-muted-foreground"},detail);
const X=project=>project.title,pt=name=>name,UC=()=>"创建者",xC=()=>"任务",Zb=()=>"打开项目";
const ce="w-full max-w-[26rem]",M=props=>h(fF,props),B=props=>h(_F,props),z=props=>h(yF,props);
/* ORIGINAL_HOSTS */

import {SSHDirectory} from "./sciauto-subagents.js";
import {HostDesktop} from "./sciauto-gui.js";
import {HostTerminal} from "./sciauto-terminal.js";
import {readDirectories,observedPath,reconcileSelection} from "./sciauto-host-watch.js";
import {AgentInstructions} from "./sciauto-agent-instructions.js";
import {EcosystemHubPanel} from "./sciauto-ecosystem-manager.js";
import {ReleaseCenterPanel} from "./sciauto-release-center.js";
const facets=[["@overview","概览",Ne],["@environment","环境",File],["@terminal","终端",terminalIcon],["@desktop","桌面",Ne],["@servers","SSH 服务器",Ne],["@settings","设置",et],["@about","关于与更新",et]];
function projectColumn(nav){
  const programs=nav.projects.map(p=>({to:[p.id],label:p.title,ref:{kind:"project",mine:p.role==="owner",project:{...p,kind:"explicit",taskCount:p.count,creatorName:p.ownerLabel}}}));
  const facetsRows=facets.map(([id,label,icon])=>({to:[id],label:globalThis.sciautoText(label),ref:{kind:"facet",icon}}));
  const tasks=nav.tasks.filter(t=>t.personal).map(task=>({to:["@task-"+task.id],label:task.title,ref:{kind:"task",task,icon:File}}));
  return {key:"projects",type:"list",start:1,items:[...facetsRows,...programs,...tasks],sections:[
    {label:"这台主机",size:facetsRows.length},{label:"项目",size:programs.length},{label:"任务",size:tasks.length}]};
}
function rootPath(){return wide.matches?["local","@overview"]:["local"];}
function directoryColumn(id,path,start,data){
  const key=id+"/"+path;
  if(!data)return {key,type:"status",status:"loading",label:"正在读取目录"};
  if(data.error)return {key,type:"status",status:"error",label:data.error};
  return {key,type:"list",start,empty:"空目录",items:data.items.map(row=>({
    to:[row.name],label:row.name,ref:{kind:row.directory?"dir":"file",entry:row,projectId:id}}))};
}
function directoryView(project,path,files){
  const columns=[];
  let folder="",selected=null;
  for(let depth=2;project && depth<=path.length;depth++){
    const col=directoryColumn(project.id,folder,depth,files[project.id+"/"+folder]);
    columns.push(col);
    selected=col.items?.find(row=>row.label===path[depth]);
    if(selected?.ref.kind!=="dir")break;
    folder=selected.ref.entry.path;
  }
  return columns;
}
function useDirectory(project,path,request,watch){
  const [files,set]=Q.useState({}),[retry,again]=Q.useReducer(n=>n+1,0);
  const columns=directoryView(project,path,files);
  const last=columns.at(-1);
  const keys=JSON.stringify(columns.map(column=>column.key)),id=project?.id;
  Q.useEffect(()=>{
    if(!id)return;
    let active=true,timer,inFlight=false;
    const isHidden=()=>typeof document!=="undefined"&&document.visibilityState==="hidden";
    async function poll(){
      clearTimeout(timer);
      if(!active||inFlight||isHidden())return;
      inFlight=true;
      try{
        const apply=watch.current();
        const next=await readDirectories(JSON.parse(keys),id,request,()=>active);
        if(!active)return;
        set(old=>JSON.stringify(old)===JSON.stringify(next)?old:next);
        apply(next);
      }finally{
        inFlight=false;
        if(active&&!isHidden())timer=setTimeout(poll,2000);
      }
    }
    const onVis=()=>{if(!isHidden())poll();else clearTimeout(timer);};
    if(typeof document!=="undefined")document.addEventListener("visibilitychange",onVis);
    poll();
    return ()=>{active=false;clearTimeout(timer);if(typeof document!=="undefined")document.removeEventListener("visibilitychange",onVis);};
  },[id,keys,retry,request]);
  if(last?.status==="error")last.onRetry=again;
  return {columns,data:files,reset:()=>set({}),refresh:again};
}
function useOpenProject(request,go){
  const current=Q.useRef(null),[busy,lock]=Q.useState(false),[error,fail]=Q.useState("");
  function cancel(){current.current=null;lock(false);fail("");}
  Q.useEffect(()=>()=>{current.current=null;},[]);
  async function open(project){
    if(current.current)return;
    const ticket={};current.current=ticket;lock(true);fail("");
    try{
      const result=await request("host-open",{project:project.id});
      if(current.current===ticket && result.project===project.id)go("/project/"+project.id,{hostWorker:result});
    }catch(e){if(current.current===ticket)fail(e.message);}
    finally{if(current.current===ticket){current.current=null;lock(false);}}
  }
  return {open,busy,error,cancel};
}
function hostSelection(){
  const prior=history.state?.hostPath;
  return Array.isArray(prior) && prior[0]==="local"?prior:rootPath();
}
function currentMember(columns,path){
  const relative=path.slice(2).join("/");
  return columns.flatMap(column=>column.items||[]).find(row=>row.ref.entry.path===relative)?.ref.entry;
}
function useHostTrail(path,move){
  const state=Q.useRef({paths:[path],at:0});
  const trail=state.current;
  function select(next){
    trail.paths=trail.paths.slice(0,trail.at+1);
    if(next.join("/")!==trail.paths[trail.at].join("/")){trail.paths.push(next);trail.at++;}
    move(next);
  }
  function step(delta){trail.at+=delta;move(trail.paths[trail.at]);}
  function remap(prior,next){
    trail.paths=trail.paths.map(p=>renamedPath(p,prior,next));return trail.paths[trail.at];
  }
  function rename(prior,next){move(remap(prior,next));}
  return {select,rename,remap,canBack:trail.at>0,canForward:trail.at+1<trail.paths.length,back:()=>step(-1),forward:()=>step(1)};
}

function TriHostQuotaAndCatalogCard({request}){
  const [quota,setQuota]=Q.useState(null);
  const [filter,setFilter]=Q.useState("");
  const [revision,refresh]=Q.useState(0);
  Q.useEffect(()=>{
    if(!request)return;
    let active=true;
    setQuota(null);
    request("lab-resources",{project:"default",op:"r12-quota-ledger",args:{}})
      .then(res=>{if(active)setQuota(res);})
      .catch(error=>{if(active)setQuota({unavailable:true,reason:error.message});});
    return ()=>{active=false;};
  },[request,revision]);
  const retry=h("button",{type:"button",onClick:()=>refresh(n=>n+1),"aria-label":"刷新模型目录",className:"rounded-full border border-border/70 bg-background/80 px-2.5 py-0.5 text-[11px] text-muted-foreground hover:text-foreground"},"刷新");
  if(!quota)return h("p",{role:"status",className:"text-xs text-muted-foreground"},"正在读取目录…");
  if(quota.unavailable)return h("p",{role:"status",className:"flex items-center gap-2 text-xs text-muted-foreground"},h(QuotaObservation,{failed:true})," 配额目录读取失败 ",quota.reason,retry);
  const pools=quota.pools||{};
  const catalog=(quota.catalog||[]).filter(m=>!filter||m.label.toLowerCase().includes(filter.toLowerCase())||m.id.toLowerCase().includes(filter.toLowerCase()));
  const poolRows=Object.entries(pools).map(([key,pool])=>[pool.label||key,key]);
  return h("div",{"aria-label":"三宿主配额与动态模型目录",className:"space-y-2.5 rounded-2xl border border-border/70 bg-card/50 p-3.5 text-xs"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("span",{className:"inline-flex items-center gap-1.5 font-medium text-foreground"},h(GaugeMeterSvg,{className:"size-3.5 text-teal-400"}),"本机用量账本与模型目录"),
      retry),
    h("div",{className:"flex flex-wrap items-center gap-1.5"},
      h(QuotaObservation,{record:quota}),
      h("span",null,"外发策略拦截 "+(quota.a6apiBlockedCount??"未知")+" · 未核验拒发 "+(quota.unverifiedBlockedCount??"未知"))),
    poolRows.length>0&&h("div",{className:"space-y-1.5 rounded-xl border border-border/50 bg-background/60 p-2.5"},
      poolRows.map(([name,key])=>{
        const pool=pools[key];
        const incomplete=pool.partialRounds||pool.unreportedRounds;
        const usage=pool.rounds>(pool.unreportedRounds||0)?(incomplete?"至少 ":"")+Number(pool.usedTokens).toLocaleString()+" tok":"未观测";
        return h("div",{key,className:"flex flex-wrap items-center justify-between gap-2 text-[11px]"},
          h("span",{className:"font-medium text-foreground/90"},name),
          h("code",{className:"font-mono text-muted-foreground tabular-nums"},usage+" · "+(pool?.dispatchAttempts??"未知")+" 次发送尝试 · "+(pool?.rounds??"未知")+" 个已记录回合"+(pool?.partialRounds?"（"+pool.partialRounds+" 个回合仅报告单边用量）":"")+(pool?.unreportedRounds?"（"+pool.unreportedRounds+" 个未报告用量）":"")));
      })),
    h("p",{className:"text-xs text-muted-foreground"},"通过内置多协议模型网关、可选本机聚合网关或容器 HostPair 配对桥统一核验模型目录与流量预算。"),
    quota.usageSource&&h("p",{className:"text-[11px] text-muted-foreground leading-relaxed"},quota.usageSource),
    quota.softLimitSource&&h("p",{className:"text-[11px] text-muted-foreground leading-relaxed"},quota.softLimitSource),
    quota.balancedRecommendedModel&&h("p",{className:"text-[11px] font-medium text-sky-600 dark:text-sky-400"},
      `均衡推荐型号：${quota.balancedRecommendedModel}`),
    quota.countSource&&h("p",{className:"text-[11px] text-muted-foreground"},quota.countSource),
    h("input",{"aria-label":"检索模型目录",placeholder:"按名称或型号筛选已准入模型…",value:filter,onChange:e=>setFilter(e.target.value),className:"mt-1 w-full rounded-lg border bg-background px-2.5 py-1.5 text-xs"}),
    ...[["verified","已准入可用"],["discovered","已发现 · 未核验（默认拒发）"],["preset","产品预置"],["unavailable","当前不可用"]].map(([status,label])=>{
      const items=catalog.filter(m=>(m.catalogState||(m.status==="admitted"?"verified":"discovered"))===status);
      if(!items.length)return null;
      return h("details",{key:status,className:"rounded-lg border border-border/50 bg-background/40 px-2.5 py-1.5 text-[11px]"},
        h("summary",{className:"cursor-pointer select-none font-medium text-foreground/90"},`${label}（${items.length}）`),
        h("ul",{"aria-label":label,className:"mt-1.5 max-h-40 space-y-1 overflow-y-auto"},
          items.map(m=>h("li",{key:m.id,className:"flex items-center justify-between gap-2 rounded-md border border-border/40 bg-background/80 px-2 py-1"},
            h("span",{className:"truncate","data-sciauto-tip":m.id},m.label),h("code",{className:"shrink-0 font-mono text-[10px] text-muted-foreground"},m.id+" · "+m.group+(m.source?" · "+m.source:""))))));
    }));
}

function HostSummary({selection,nav,openTask,preferences,request,select,go}){
  const jumpFromRelease=(route)=>{
    if(route==="automations")go?.("/automations");
    else if(route==="settings"||route==="skills")select?.(["local","@settings"]);
    else go?.("/");
  };
  if(selection?.to[0]==="@servers")return h("section",{className:"min-w-0 flex-1 overflow-auto p-4","aria-label":"SSH 服务器"},h(SSHDirectory,{request}));
  const facts=nav.hostInfo;
  const rows=selection?.to[0]==="@environment"?[["操作系统",facts.system],["体系结构",facts.machine],["逻辑处理器",facts.cpu],["Python",facts.python],["SQLite",facts.sqlite]]:
    [["主机",nav.host],["项目",nav.projects.length],["个人任务",nav.tasks.filter(t=>t.personal).length]];
  if(selection?.ref.task)return h("section",null,h(_F,{title:selection.label,sub:"个人任务"}),h(b,{onClick:()=>openTask(selection.ref.task)},"打开任务"));
  if(selection?.to[0]==="@about")return h("section",{className:"space-y-4 p-4"},h(_F,{title:"关于与更新",sub:nav.host}),h(ReleaseCenterPanel,{project:null,request,onNavigateWorkspace:jumpFromRelease}));
  if(selection?.to[0]==="@settings")return h("section",{className:"space-y-4 p-4"},h(_F,{title:"设置与跨端扩展",sub:nav.host}),
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h(b,{variant:"outline",size:"sm","data-local-action":"appearance",onClick:preferences},"外观与常规偏好"),
      h(b,{variant:"ghost",size:"sm","data-jump-about":"true",onClick:()=>select?.(["local","@about"])},"版本与更新中心 →")),
    h(AgentInstructions,{request}),
    h(EcosystemHubPanel,{project:null,request,writable:true}));
  return h("section",{className:"mx-auto w-full max-w-lg space-y-4 p-4"},h(_F,{title:selection?.label||nav.host,sub:"这台主机"}),
    h("dl",{className:"divide-y rounded-2xl border bg-card/30 px-4"},rows.map(([name,value])=>h("div",{key:name,className:"flex justify-between gap-4 py-2.5 text-sm"},h("dt",{className:"text-muted-foreground"},name),h("dd",{className:"font-medium tabular-nums"},value)))),
    h(TriHostQuotaAndCatalogCard,{request}));
}
function Inspector({nav,selection,openTask,preferences,project,item,actions,request,open,select,go}){
  if(item?.directory)return h(_E,{ctx:{project},projectId:project.id,dir:item.path});
  if(item)return h(FileDetails,{project,item,actions,request});
  if(project)return h(vE,{ctx:{state:"online",actions:{openProject:open}},project});
  return h(HostSummary,{nav,selection,openTask,preferences,request,select,go});
}
const wide=matchMedia("(min-width:64rem)");
function observeWidth(notify){wide.addEventListener("change",notify);return ()=>wide.removeEventListener("change",notify);}
function Finder({state,open,request,nav,openTask,preferences,go}){
  const {projects,files,project,path,item,actions,select}=state;
  const desktop=Q.useSyncExternalStore(observeWidth,()=>wide.matches);
  const selection=projects.items.find(row=>row.to[0]===path[1]);
  const terminal=path[1]==="@terminal";
  const [visited,visit]=Q.useState(terminal);
  Q.useEffect(()=>{if(terminal)visit(true);},[terminal]);
  const menu=row=>["task","facet"].includes(row.ref.kind)?null:hostMenu(project,row,actions,open);
  function activate(row){
    if(row.ref.task)return openTask(row.ref.task);
    if(row.ref.entry&&!row.ref.entry.directory)return actions.preview(row.ref.entry);
    select(["local",...row.to]);
  }
  return h(HostDirectory.Provider,{value:files.data},h("div",{className:"flex min-h-0 flex-1"},
    h(oE,{columns:[projects,...files.columns],path,onSelect:select,onOpen:activate,
      renderMenu:menu,clickToOpen:!desktop,className:"min-w-0"}),
    (terminal||visited)&&h(HostTerminal,{visible:terminal,request}),
    path[1]==="@desktop"&&h(HostDesktop,{request}),
    !terminal&&path[1]!=="@desktop"&&(desktop?h(uF,{className:"min-w-[21rem] flex-1"},h(Inspector,{nav,selection,openTask,preferences,project,item,actions,request,open,select,go})):
     selection?.ref.kind==="facet"&&h("div",{className:"min-w-0 flex-1 overflow-auto"},h(HostSummary,{selection,nav,openTask,preferences,request,select,go})))));
}
function useSelectionWatch(watch,path,io,trail,notify){
  const current=Q.useRef(path),missing=Q.useRef(null);
  if(current.current!==path){current.current=path;missing.current=null;}
  watch.current=()=>{
    const target=io.target();
    return data=>{
      if(current.current!==path)return;
      const status=observedPath(data,path[1],path.slice(2));
      reconcileSelection(status,missing,parent=>{
        trail.select(["local",path[1],...(parent?parent.split("/"):[])]);
        notify("所选成员已移出或暂时无法读取");
      },result=>io.observe(target,result));
    };
  };
}
function useBrowserState(nav,request,action){
  const [path,setPath]=Q.useState(hostSelection);
  const projects=projectColumn(nav);
  const project=projects.items.find(item=>item.to[0]===path[1])?.ref.project;
  const watch=Q.useRef(null),io=useFileActions(project,request);
  const files=useDirectory(project,path,request,watch);
  const [deleteTarget,setDeleteTarget]=Q.useState(null);
  const item=currentMember(files.columns,path),search=useSearch(project,path,item,request);
  const trail=useHostTrail(path,next=>{
    io.clear();action.cancel();search.queryTo("");
    if(next[1]!==path[1])files.reset();
    history.replaceState({...history.state,hostPath:next},"");setPath(next);
  });
  const reveal=row=>trail.select(["local",project.id,...row.path.split("/")]);
  const clipboard=useCopyClipboard(project?.id),[copyNotice,notifyCopy]=Q.useState("");
  Q.useEffect(()=>notifyCopy(""),[project?.id]);
  useSelectionWatch(watch,path,io,trail,notifyCopy);
  function deleted(result){
    const removed=result.path.split("/");
    const selected=path.slice(2);
    if(removed.every((part,i)=>selected[i]===part))trail.select(["local",project.id,...removed.slice(0,-1)]);
    setDeleteTarget(null);files.refresh();notifyCopy("已移入工程回收目录："+result.path);
  }
  function copied(message){clipboard.close();files.refresh();notifyCopy(message);}
  const publishMove=useMoveEvents(project?.id,({before,after})=>{
    const base=["local",project.id];
    const next=trail.remap([...base,...before.split("/")],[...base,...after.split("/")]);
    if(next.join("/")!==path.join("/")){
      history.replaceState({...history.state,hostPath:next},"");setPath(next);
    }
    io.relocate(before,after);files.refresh();
  });
  function moved(before,after){clipboard.consumed();publishMove(before,after);notifyCopy("已移动到 "+after);}
  const [renameTarget,setRenameTarget]=Q.useState(null);
  function rename(item){
    const parent=item.path.split("/").slice(0,-1).join("/");
    const folder=files.data[project.id+"/"+parent]?.folder;
    if(folder)setRenameTarget({project:project.id,folder,item});
  }
  function renamed(result){
    const base=["local",renameTarget.project];
    trail.rename([...base,...renameTarget.item.path.split("/")],[...base,...result.path.split("/")]);
    setRenameTarget(null);files.refresh();
  }
  const actions={...io,rename,remove:item=>setDeleteTarget({project:project.id,item}),clipboard,preview:row=>{reveal(row);io.preview(row);}};
  Q.useEffect(()=>{
    const home=()=>trail.select(rootPath());
    const pick=ev=>{if(Array.isArray(ev?.detail)&&ev.detail[0]==="local")trail.select(ev.detail);};
    window.addEventListener("sciauto-host-root",home);
    window.addEventListener("sciauto-host-select",pick);
    return ()=>{window.removeEventListener("sciauto-host-root",home);window.removeEventListener("sciauto-host-select",pick);};
  });
  return {path,projects,project,item,files,actions,search,trail,clipboard,deleteTarget,deleted,closeDelete:()=>setDeleteTarget(null),copyNotice,copied,moved,renameTarget,renamed,closeRename:()=>setRenameTarget(null),select:trail.select,reveal};
}
function HostContent({state,action,nav,request,openTask,preferences,opened,go}){
  const {actions,search,project,reveal}=state;
  if(actions.view)return h(PreviewSurface,{view:actions.view,close:actions.clear,download:actions.download,project,request,opened});
  if(search.active)return h(SearchPanel,{search,project,actions,reveal,request});
  return h(Finder,{state,open:action.open,request,nav,openTask,preferences,go});
}
function fileBase64(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.onerror=()=>reject(Error("读取本机文件失败"));
    reader.readAsDataURL(file);
  });
}
import {DeleteForm} from "./sciauto-host-delete.js";
import {HostEdit,HostDraft} from "./sciauto-edit-conflict.js";
import {useMoveEvents,movedPath,MoveForm} from "./sciauto-host-move.js";
import {useCopyClipboard,CopyForm} from "./sciauto-host-copy.js";
import {RenameForm,renamedPath} from "./sciauto-host-rename.js";
import {CreateControls} from "./sciauto-host-create.js";
function FolderUpload({state,request}){
  const input=Q.useRef(null),lock=Q.useRef(false),[message,tell]=Q.useState("");
  const {project,search,actions,files}=state;
  const folder=files.data[project?.id+"/"+search.folder]?.folder;
  if(!folder || project.role==="reader" || actions.view || search.active)return null;
  if(state.path.length>2 && !state.item)return null;
  async function upload(list){
    if(lock.current)return;
    lock.current=true;
    const completed=[];
    try{
      for(const file of list){
        if(file.size>16*1024*1024)throw Error("文件超过 16 MiB");
        const result=await request("upload-member",{project:project.id,folder,name:file.name,encoded:await fileBase64(file)});
        completed.push(result.name);
      }
      tell("已上传 "+completed.join("、"));
    }catch(e){tell((completed.length?"已上传 "+completed.join("、")+"。":"")+e.message);}
    finally{lock.current=false;files.refresh();}
  }
  return h("div",{className:"flex items-center gap-2 px-4 py-1",onDragOver:e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault();},
    onDrop:e=>{if(!e.dataTransfer.files.length)return;e.preventDefault();upload([...e.dataTransfer.files]);}},
    state.clipboard.item&&h(b,{variant:"ghost",size:"sm",onClick:()=>state.clipboard.paste(folder)},"粘贴到此目录"),
    h(CreateControls,{project,folder,request,refresh:files.refresh,notify:tell}),
    h("input",{ref:input,type:"file",multiple:true,hidden:true,"aria-label":"选择上传文件",
      onChange:e=>{const items=[...e.target.files];e.target.value="";upload(items);}}),
    h(b,{variant:"ghost",size:"sm",onClick:()=>input.current.click(),"aria-label":"上传到此目录"},"上传到此目录"),
    message&&h("span",{role:"status",className:"text-xs"},message));
}
function NarrowProjectAction({state,open}){
  if(!state.project || state.item || state.search.active || state.actions.view)return null;
  return h("div",{className:"px-3 py-1 lg:hidden"},h(bE,{icon:ke,label:Zb(),onClick:()=>open(state.project)}));
}
export function Hosts({nav,request,go,preferences}){
  const action=useOpenProject(request,go),state=useBrowserState(nav,request,action);
  const [draft,setDraft]=Q.useState(null);
  Q.useEffect(()=>setDraft(null),[state.project?.id]);
  return h("section",{className:"flex min-h-0 min-w-0 flex-1 flex-col"},
    h(Toolbar,{...state,nav,clearPreview:state.actions.clear}),
    state.clipboard.target&&h(state.clipboard.mode==="move"?MoveForm:CopyForm,{target:state.clipboard.target,request,
      done:state.clipboard.mode==="move"?state.moved:state.copied,close:state.clipboard.close}),
    state.deleteTarget&&state.deleteTarget.project===state.project?.id&&h(DeleteForm,{target:state.deleteTarget,request,done:state.deleted,close:state.closeDelete}),
    state.renameTarget&&h(RenameForm,{target:state.renameTarget,request,done:state.renamed,close:state.closeRename}),
    draft&&draft.project===state.project?.id&&h(HostDraft,{file:draft,request,close:()=>setDraft(null),reopen:state.actions.preview}),
    h(HostContent,{state,action,nav,request,preferences,opened:setDraft,go,openTask:t=>go("/project/"+t.project+"/chat/"+t.id)}),
      h(NarrowProjectAction,{state,open:action.open}),h(FolderUpload,{key:state.path.join("/"),state,request}),
      state.item&&!state.item.directory&&!state.actions.view&&h("div",{className:"px-4 py-1"},
        h(b,{variant:"outline",size:"sm",disabled:!!state.actions.busy,onClick:()=>state.actions.worker(state.item)},"用受限 Worker 读取文件")),
    state.actions.busy && h("div",{role:"status",className:"flex items-center gap-2 px-4 py-2 text-sm"},state.actions.busy,
      h(b,{variant:"ghost",size:"sm",onClick:state.actions.clear},"取消")),
    action.busy && h("p",{role:"status",className:"px-4 py-2 text-sm"},"正在核验受限 Worker…"),
    action.error && h("p",{role:"alert",className:"px-4 py-2 text-sm text-destructive"},action.error),
    state.copyNotice&&h("p",{role:"status",className:"px-4 py-2 text-sm"},state.copyNotice),
    state.actions.notice && h("p",{role:"status",className:"px-4 py-2 text-sm"},state.actions.notice));
}
