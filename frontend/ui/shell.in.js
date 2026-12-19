import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as oa,s as aa,l as G,f as W,d as U,n as ta,i as $i,a as Yi,m as ea,c as Xi,h as Qi} from "./sidebar-dwq0w3K0.js";
import {r as z,t as Button} from "./sciauto-button-primitive.js";
import {t as H} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Kc} from "./badge-BQ9sEQhJ.js";
import {r as An} from "./useChatShell-3FWyUpnq.js";
import {t as Mn} from "./AiScanIcon-BesHSapH.js";
import {t as Da} from "./Search01Icon-uevAzKav.js";
import {t as ui} from "./FolderOpenIcon-CdS9YTFE.js";
import {t as LaptopGlyph} from "./LaptopIcon-bfM_4rhY.js";
import {SciAutoBrandSvg} from "./sciauto-icons.js";
import {ReleaseBadgeModalTrigger} from "./sciauto-release-center.js";
/* ICONS */
const Q=react(), $=jsx(), h=Q.createElement, Ra=false, S7="group-hover/menu-item:bg-sidebar-accent";
function Wi({host:e,surface:t}){
  const ring={background:"ring-background",popover:"ring-popover",status:"ring-chat-status",sidebar:"ring-sidebar"}[t];
  const off={background:"bg-[color-mix(in_oklab,var(--muted-foreground)_50%,var(--background))]",popover:"bg-[color-mix(in_oklab,var(--muted-foreground)_50%,var(--popover))]",status:"bg-[color-mix(in_oklab,var(--muted-foreground)_50%,var(--chat-status))]",sidebar:"bg-[color-mix(in_oklab,var(--muted-foreground)_50%,var(--sidebar))]"}[t];
  return h("span",{className:"relative block"},h(H,{icon:LaptopGlyph,strokeWidth:2,className:"size-3.5"}),h("span",{"aria-hidden":true,className:`absolute -right-px -bottom-px size-1.5 rounded-full ring-2 ${ring} ${e.online?"bg-emerald-500":off}`}));
}
const Context=Q.createContext(null), useShell=()=>Q.useContext(Context);
const bh=()=>"新任务", d_=()=>"图像生成", S_=()=>"矢量图", dZ=()=>"主机", Ug=()=>"智能体", e_=()=>"实验室", Hh=()=>"搜索";
const yn=({count})=>count?count+" 个任务":"暂无任务";
const Rr=({className,children})=>h("span",{className:z("truncate",className)},children);
const Pn=({detail,host})=>h("span",{className:"flex w-full justify-between text-xs text-muted-foreground"},detail,h("span",null,host));
const K=ui;
function E7(project,_owner,_cleanup,rows){return {project,rows};}
function b7({actions:{project,rows}}){
  return h("div",{className:"absolute right-2 top-0 flex gap-1 opacity-0 group-hover/menu-item:opacity-100 focus-within:opacity-100"},
    project.role!=="reader"&&h("button",{type:"button","data-sciauto-tip":"新任务","aria-label":"在"+project.title+"中新建任务",
      onClick:()=>rows.newTask(project)},"+"),
    h("button",{type:"button","data-sciauto-tip":"归档工程","aria-label":"归档 "+project.title,onClick:()=>rows.archive(project)},"⌑"),
    h("button",{type:"button","data-sciauto-tip":"项目设置","aria-label":"项目信息",onClick:()=>rows.info(project)},"⋯"));
}
/* PROJECT_ROW */
function H7(){
  const {home}=useShell();
  return h(U,{onClick:home,"aria-label":"SCIAuto 个人主页","data-sciauto-tip":"返回 SCIAuto 主页",className:"flex-1 gap-2 font-medium"},
    h(SciAutoBrandSvg,{className:"size-5 shrink-0"}),
    h("span",{className:"font-semibold tracking-tight"},"SCIAuto"),
    h("span",{className:"text-xs text-muted-foreground"},"个人"));
}
function G7({className}){return h(Qi,{className,"aria-label":"开合侧栏"});}
function $e({to,search,children,...props}){
  const shell=useShell();
  const url=to==="/chat"?(search?.project?"/project/"+search.project:"/"):to;
  return h("a",{...props,href:url,onClick:event=>{event.preventDefault();
    if(url==="/hosts" && location.pathname===url)window.dispatchEvent(new Event("sciauto-host-root"));
    else shell.go(url);}},children);
}
function Group({title,action,children}){
  return h($i,{className:"p-1"},h("div",{className:"flex min-h-8 items-center justify-between px-2 text-xs text-muted-foreground"},
    title,action),h(Yi,null,h(G,null,children)));
}
function sortable(shell,kind,id,group){
  const type="application/x-sciauto-sidebar";
  return {draggable:true,"data-sidebar-item":id,"data-sidebar-group":group,
    onDragStart:e=>{e.dataTransfer.setData(type,JSON.stringify({kind,id,group}));e.dataTransfer.effectAllowed="move";},
    onDragOver:e=>{if(e.dataTransfer.types.includes(type))e.preventDefault();},
    onDrop:e=>{
      const value=e.dataTransfer.getData(type);
      if(!value)return;
      e.preventDefault();
      try{const source=JSON.parse(value);if(source.group===group && source.kind===kind && source.id!==id)shell.move(kind,source.id,id);}
      catch{return;}
    },
    onKeyDown:e=>{
      if(!e.altKey || !["ArrowUp","ArrowDown"].includes(e.key))return;
      const row=e.currentTarget,other=e.key==="ArrowUp"?row.previousElementSibling:row.nextElementSibling;
      if(other?.dataset.sidebarGroup!==group)return;
      e.preventDefault();
      const neighbor=other.dataset.sidebarItem;
      if(e.key==="ArrowUp")shell.move(kind,id,neighbor);else shell.move(kind,neighbor,id);
    }};
}
function TaskRow({task,shell}){
  return h(W,sortable(shell,"tasks",task.id,task.pinned?"pinned":"chats-"+task.project),h(U,{isActive:task.id===shell.selection.chat,onClick:()=>shell.go("/project/"+task.project+"/chat/"+task.id),
    className:"h-auto rounded-md px-2.5 py-1"},h("span",{className:"truncate text-[13px]"},task.title)),
    task.role!=="reader"&&h("button",{type:"button",style:{top:"50%",transform:"translateY(-50%)",minWidth:24},
      className:"absolute right-2 rounded-md opacity-0 group-hover/menu-item:opacity-100 focus:opacity-100",
      "aria-label":task.title+" 操作",onClick:()=>shell.edit(task)},"⋯"));
}
function taskRows(shell,tasks){return tasks.map(task=>h(TaskRow,{key:task.id,task,shell}));}
function MissionSidebarEntry(){
  const shell=useShell();
  const count=Number(shell.inboxCount)||0;
  const active=["/mission-control","/inbox","/automations"].includes(shell.selection?.page);
  return h($i,{className:"p-1 pt-0"},h(Yi,null,h(G,null,
    h(W,null,h(U,{isActive:active,"data-sidebar-mission-control":"true",onClick:()=>shell.go("/mission-control"),className:"justify-between gap-2 font-medium"},
      h("span",{className:"truncate"},"总控与自动化"),
      count>0&&h("span",{"data-inbox-badge":"true",className:"sciauto-inbox-badge"},String(count)))))));
}
function SidebarReleasePill({shell}){
  return h("div",{className:"px-2.5 pt-1 pb-1.5"},
    h(ReleaseBadgeModalTrigger,{
      preload:true,
      project:shell.project?.personal?null:shell.project,
      request:shell.request,
      onNavigateWorkspace:route=>{
        if(route==="automations")shell.go("/automations");
        else if(route==="settings"||route==="skills"){
          const targetPath=["local","@settings"];
          if(typeof location!=="undefined"&&location.pathname==="/hosts"&&typeof CustomEvent==="function"){
            history.replaceState({...history.state,hostPath:targetPath},"");
            window.dispatchEvent(new CustomEvent("sciauto-host-select",{detail:targetPath}));
          }else{
            shell.go("/hosts",{hostPath:targetPath});
          }
        }else shell.home();
      },
    }));
}
function M7(){
  const shell=useShell(), {nav,project}=shell;
  const rows={myUserId:undefined,hostById:new Map([[undefined,nav.host]]),canCleanup:()=>false,info:shell.info,archive:p=>shell.archive(p.id,null),newTask:shell.newProjectChat};
  if(!project || project.personal) return h(Q.Fragment,null,
    h(MissionSidebarEntry),
    nav.tasks.some(t=>t.pinned)&&h(Group,{title:"置顶任务"},taskRows(shell,nav.tasks.filter(t=>t.pinned))),
    h(Group,{title:"项目",action:h(Button,{size:"sm",variant:"ghost",onClick:shell.create,"aria-label":"新建项目"},"+")},
      nav.projects.map(p=>h(D7,{key:p.id,reorder:sortable(shell,"projects",p.id,"projects"),project:p,taskCount:p.count,rows,onEnter:()=>shell.go("/project/"+p.id)}))),
    h(Group,{title:"任务",action:h(Button,{size:"sm",variant:"ghost",onClick:shell.newChat,"aria-label":"新建个人任务"},"+")},
      taskRows(shell,nav.tasks.filter(t=>t.personal && !t.pinned))),
    h(SidebarReleasePill,{shell}));
  const tasks=nav.tasks.filter(t=>t.project===project.id);
  return h(Q.Fragment,null,h(MissionSidebarEntry),h(Group,{title:""},h(W,null,h(U,{onClick:shell.home},"← 返回")),
    h(D7,{project,taskCount:tasks.length,rows,onEnter:()=>shell.info(project)})),
    tasks.some(t=>t.pinned)&&h(Group,{title:"置顶任务"},taskRows(shell,tasks.filter(t=>t.pinned))),
    h(Group,{title:"项目任务",action:project.role!=="reader"&&h(Button,{size:"sm",variant:"ghost","aria-label":"新建会话",onClick:shell.newChat},"+")},
      tasks.length?taskRows(shell,tasks.filter(t=>!t.pinned)):h(W,{className:"px-3 py-1 text-xs text-muted-foreground"},"还没有任务")),
    h(SidebarReleasePill,{shell}));
}
function Y7(){
  const shell=useShell(), host={id:"local",kind:"local",online:true,name:shell.nav.host};
  const Se=e=>e.name,n=()=>"local",Sn={local:()=>"这台主机"},r=["local"];
  const row=/* ORIGINAL_HOST_ROW */;
  return h(Q.Fragment,null,
    h(Group,{title:"本地设备"},row(host)),
    h(SidebarReleasePill,{shell}));
}
function OriginalSidebar(){
  const shell=useShell(),S=shell.project?.personal?null:shell.project,C=shell.selection.page||"/chat",T=C==="/chat"&&!shell.selection.chat,x=null;
  const o=()=>shell.show("智能体"), f=()=>shell.show("搜索"), b=()=>{};
  const e=shell.home, u=shell.create;
  return /* NAVIGATION */
}
function Frame({header,children}){
  return /* CONTENT */
}
export function Shell({model,header,children}){
  return h(Context.Provider,{value:model},h(OriginalSidebar),h(Frame,{header},children));
}
