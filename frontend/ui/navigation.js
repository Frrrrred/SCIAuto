import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Folder} from "./FolderOpenIcon-CdS9YTFE.js";
import {t as Star} from "./Layers01Icon-DFfx8VMx.js";
import {t as Task} from "./AiScanIcon-BesHSapH.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const React=react(), h=React.createElement;
const tabs=[{id:"pinned",icon:Star,label:()=>"置顶"},{id:"projects",icon:Folder,label:()=>"项目"},
  {id:"tasks",icon:Task,label:()=>"任务"}];

function Results({query,nav,request,go,Result,Group}) {
  const [expanded,expand]=React.useState(null);
  const [value,set]=React.useState(null),[error,fail]=React.useState("");
  React.useEffect(()=>{
    let active=true;
    const timer=setTimeout(async()=>{
      try{const result=await request("navigation",{query});if(active){set(result);fail("");}}
      catch(e){if(active){fail(e.message);set(null);}}
    },300);
    return ()=>{active=false;clearTimeout(timer);};
  },[query]);
  if(error)return h("p",{role:"alert"},error);
  if(!value)return h("p",{role:"status",className:"px-3 py-2 text-sm"},"搜索中…");
  const task=(r)=>h(Result,{key:r.id,value:r.id,icon:Task,name:r.title,description:r.projectTitle,
    onSelect:()=>go("/project/"+r.project+"/chat/"+r.id)});
  const project=(r)=>h(Result,{key:r.id,value:r.id,icon:Folder,name:r.title,description:r.workdir,
    onSelect:()=>query.trim()?go("/project/"+r.id):expand(id=>id===r.id?null:r.id)});
  function projectWithTasks(r){
    if(query.trim()||expanded!==r.id)return project(r);
    const children=value.tasks.filter(t=>t.project===r.id&&(nav!=="all"||!t.pinned));
    return h(React.Fragment,{key:r.id},project(r),h("div",{className:"ml-5 border-l pl-1","aria-label":r.title+"的任务"},
      children.length?children.map(task):h("p",{className:"px-3 py-1 text-xs text-muted-foreground"},"暂无任务")));
  }
  const groups=[["pinned","置顶",value.tasks.filter(t=>t.pinned),task],
    ["projects","项目",value.projects,projectWithTasks],["tasks","任务",nav==="all"?value.tasks.filter(t=>!t.pinned&&(query.trim()||t.personal)):value.tasks,task]];
  return groups.filter(([id,,rows])=>(nav==="all"||nav===id)&&rows.length)
    .map(([id,title,rows,row])=>h(Group,{key:id,heading:title},rows.map(row)));
}
const LazySearchModal=typeof React.lazy==="function"?React.lazy(()=>import("./sciauto-command.js").then(({n:Search,i:Result,s:Group})=>({
  default:function SearchModal({close,go,request}){
    return h(Search,{open:true,onOpenChange:open=>{if(!open)close();},title:"搜索",description:"搜索本机可访问的项目和任务",
      searchPlaceholder:"搜索项目和任务…",nav:tabs,renderList:(query,nav)=>h(Results,{key:query,query,nav,request,go,Result,Group})});
  },
}))):()=>null;
export function SearchDialog(props){
  return React.Suspense?h(React.Suspense,{fallback:null},h(LazySearchModal,props)):h(LazySearchModal,props);
}
function AssignmentForm({task,request,done}){
  const [items,load]=React.useState(null),[profile,select]=React.useState("");
  const [objective,write]=React.useState(""),[error,fail]=React.useState(""),[pending,lock]=React.useState(false);
  const intent=React.useRef(null);
  async function list(){
    try{const data=await request("subagents",{project:task.project});load(data.items);select(data.items[0]?.filename||"");}
    catch(problem){fail(problem.message);}
  }
  async function create(){
    const row=items.find(item=>item.filename===profile);
    if(!row || !objective.trim() || pending)return;
    intent.current??=crypto.randomUUID().replaceAll("-","");lock(true);
    try{
      const child=await request("delegate",{project:task.project,chat:task.id,intent:intent.current,profile,version:row.version,objective});
      done();location.assign("/project/"+child.project+"/chat/"+child.id);
    }catch(problem){fail(problem.message);}
    finally{lock(false);}
  }
  return h("div",{className:"mt-2 grid gap-2"},
    items===null?h("button",{type:"button",onClick:list},"手动委派研究任务"):
    items.length?h(React.Fragment,null,h("label",null,"工程子智能体",h(StudioSelect,{value:profile,disabled:pending,onChange:e=>{intent.current=null;select(e.target.value);}},
      items.map(row=>h("option",{key:row.filename,value:row.filename},row.name)))),
      h("label",null,"研究任务",h("textarea",{maxLength:4000,value:objective,disabled:pending,onChange:e=>{intent.current=null;write(e.target.value);}})),
      h("button",{type:"button",disabled:pending||!objective.trim(),onClick:create},"创建子会话")):
      h("p",{role:"status"},"请先在工程设置中保存子智能体。"),error&&h("p",{role:"alert"},error));
}
export function TaskEdit({task,request,done,archive}){
  const [title,setTitle]=React.useState(task.title),[pinned,pin]=React.useState(task.pinned);
  const [error,fail]=React.useState(""),[confirmDel,setConfirmDel]=React.useState(false);
  async function save(e){
    e.preventDefault();
    try{await request("edit-task",{project:task.project,chat:task.id,title,pinned});done();}
    catch(e){fail(e.message);}
  }
  const forkIntent=React.useRef(null);
  async function fork(){
    forkIntent.current??=crypto.randomUUID().replaceAll("-","");
    try{
      const branch=await request("fork-chat",{project:task.project,chat:task.id,intent:forkIntent.current});
      done();location.assign("/project/"+branch.project+"/chat/"+branch.id);
    }catch(problem){fail(problem.message);}
  }
  async function removePermanently(){
    if(!confirmDel){setConfirmDel(true);return;}
    try{
      await request("lab-resources",{project:task.project,op:"r16-project-ops",args:{action:"delete-task",chat:task.id}});
      done();location.assign("/project/"+task.project);
    }catch(problem){fail(problem.message);}
  }
  return h("form",{onSubmit:save},h("label",null,"任务名称",h("input",{required:true,autoFocus:true,maxLength:160,
    value:title,onChange:e=>setTitle(e.target.value),className:"m-2 rounded-md border px-2"})),
    h("label",null,h("input",{type:"checkbox",checked:pinned,onChange:e=>pin(e.target.checked)}),"置顶任务"),
    error&&h("p",{role:"alert"},error),h("button",{type:"submit",className:"m-2 rounded-md border px-2"},"保存"),
    h("button",{type:"button",onClick:archive,className:"m-2 rounded-md border px-2"},"归档任务"),
    h("button",{type:"button",className:"m-2 rounded-md border px-2",onClick:fork},"从此会话分叉"),
    h("button",{type:"button",onClick:removePermanently,className:"m-2 rounded-md border border-destructive/50 px-2 text-destructive"},confirmDel?"确认永久删除":"永久删除任务"),
    h(AssignmentForm,{task,request,done}));
}

export function Archives({request,changed}){
  const [data,set]=React.useState(null),[error,fail]=React.useState(""),[confirmId,setConfirmId]=React.useState("");
  const load=()=>request("archives",{}).then(set).catch(e=>fail(e.message));
  React.useEffect(()=>{load();},[]);
  async function restore(project,chat){
    try{await request("archive",{project,chat,archived:false});await load();changed();}
    catch(e){fail(e.message);}
  }
  async function cloneProj(project,title){
    try{await request("lab-resources",{project,op:"r16-project-ops",args:{action:"clone-project",title:title+" (副本)"}});await load();changed();}
    catch(e){fail(e.message);}
  }
  async function deletePermanent(project,chat,title){
    const key=project+":"+(chat||"")+(!chat?":"+title:"");
    if(confirmId!==key){setConfirmId(key);return;}
    try{
      await request("lab-resources",{project,op:"r16-project-ops",args:chat?{action:"delete-task",chat}:{action:"delete-project",confirmName:title}});
      setConfirmId("");await load();changed();
    }catch(e){fail(e.message);}
  }
  const projRow=p=>h("li",{key:p.id,className:"flex items-center justify-between gap-2 py-1"},
    h("span",{className:"truncate"},p.title),
    h("div",{className:"flex shrink-0 items-center gap-1.5 text-xs"},
      h("button",{type:"button",onClick:()=>cloneProj(p.id,p.title),className:"rounded border px-2 py-0.5"},"克隆工程"),
      h("button",{type:"button",onClick:()=>restore(p.id,null),"aria-label":"恢复 "+p.title,className:"rounded border px-2 py-0.5"},"恢复"),
      h("button",{type:"button",onClick:()=>deletePermanent(p.id,null,p.title),className:"rounded border border-destructive/50 px-2 py-0.5 text-destructive"},confirmId===p.id+"::"+p.title?"确认永久删除":"永久删除")));
  const taskRow=t=>h("li",{key:t.id,className:"flex items-center justify-between gap-2 py-1"},
    h("span",{className:"truncate"},t.title),
    h("div",{className:"flex shrink-0 items-center gap-1.5 text-xs"},
      h("button",{type:"button",onClick:()=>restore(t.project,t.id),"aria-label":"恢复 "+t.title,className:"rounded border px-2 py-0.5"},"恢复"),
      h("button",{type:"button",onClick:()=>deletePermanent(t.project,t.id),className:"rounded border border-destructive/50 px-2 py-0.5 text-destructive"},confirmId===t.project+":"+t.id?"确认永久删除":"永久删除")));
  return h("section",{"aria-label":"已归档"},h("h2",null,"已归档"),error&&h("p",{role:"alert"},error),
    data&&h("ul",null,...data.projects.map(projRow),...data.tasks.map(taskRow)),
    data&&!data.projects.length&&!data.tasks.length&&h("p",null,"暂无归档"));
}

function savedTabs() {
  try {
    const saved=JSON.parse(sessionStorage.getItem("sciauto.tabs")||"[]");
    return Array.isArray(saved)?saved.filter(id=>typeof id==="string"):[];
  } catch {return [];}
}
function useTabOrder(current) {
  const [ids,setIds]=React.useState(savedTabs), dragged=React.useRef(null);
  React.useEffect(()=>{
    if(current)setIds(prior=>prior.includes(current)?prior:[current,...prior]);
  },[current]);
  React.useEffect(()=>{sessionStorage.setItem("sciauto.tabs",JSON.stringify(ids));},[ids]);
  function drop(e,id) {
    e.preventDefault();
    const move=dragged.current;
    if(!move||move===id)return;
    const rect=e.currentTarget.getBoundingClientRect();
    const after=e.clientX>rect.left+rect.width/2;
    const ordered=ids.filter(key=>key!==move);
    ordered.splice(ordered.indexOf(id)+Number(after),0,move);
    setIds(ordered);
    dragged.current=null;
  }
  return {ids,setIds,dragged,drop};
}
function keyboardTab(e,visible,open,close) {
    const focused=visible.findIndex(t=>t.id===e.target.closest("[data-tab]")?.dataset.tab);
    if(focused<0)return;
    if(e.key==="Delete"){e.preventDefault();close(visible[focused]);return;}
    const length=visible.length;
    const steps={Home:0,End:length-1,ArrowLeft:(focused-1+length)%length,ArrowRight:(focused+1)%length};
    if(!Object.hasOwn(steps,e.key))return;
    e.preventDefault();
    const next=visible[steps[e.key]];
    e.currentTarget.querySelector('[data-tab="'+next.id+'"] button').focus();
    open(next);
}
export function SessionTabs({tasks,current,go}) {
  const {ids,setIds,dragged,drop}=useTabOrder(current);
  const visible=ids.map(id=>tasks.find(t=>t.id===id)).filter(Boolean);
  const open=task=>go("/project/"+task.project+"/chat/"+task.id);
  function close(task) {
    const index=visible.indexOf(task), next=visible[index+1]||visible[index-1];
    setIds(prior=>prior.filter(id=>id!==task.id));
    if(task.id===current)next?open(next):go("/");
  }
  const actRef=React.useRef(null);
  actRef.current=(detail={})=>{
    if(!visible.length)return;
    if(detail.action==="close-tab"){
      const curTask=visible.find(t=>t.id===current)||visible[0];
      if(curTask)close(curTask);
    }else if(detail.action==="select-tab-index"){
      const idx=Number(detail.index);
      if(!Number.isFinite(idx)||idx<0)return;
      const target=idx>=8?visible[visible.length-1]:visible[idx];
      if(target)open(target);
    }else if(detail.action==="cycle-tab"){
      const curIdx=Math.max(0,visible.findIndex(t=>t.id===current));
      const delta=Number(detail.delta)<0?-1:1;
      const next=visible[(curIdx+delta+visible.length)%visible.length];
      if(next)open(next);
    }
  };
  React.useEffect(()=>{
    if(typeof window==="undefined")return;
    const onTabAct=ev=>actRef.current?.(ev?.detail||{});
    window.addEventListener("sciauto-desktop-tab-action",onTabAct);
    return ()=>window.removeEventListener("sciauto-desktop-tab-action",onTabAct);
  },[]);
  if(!visible.length)return null;
  return h("nav",{onKeyDown:e=>keyboardTab(e,visible,open,close),className:"no-scrollbar flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto","aria-label":"打开的会话"},
    visible.map(t=>h("div",{key:t.id,"data-tab":t.id,className:"group flex min-w-0 shrink-0 items-center rounded-xl",
      draggable:true,onDragStart:e=>{dragged.current=t.id;e.dataTransfer.setData("text/plain",t.id);},
      onDragOver:e=>e.preventDefault(),onDrop:e=>drop(e,t.id),onDragEnd:()=>{dragged.current=null;}},
      h("button",{type:"button","aria-current":t.id===current?"page":undefined,onClick:()=>open(t),
        className:"max-w-40 truncate rounded-lg px-2 py-1 text-xs aria-[current=page]:bg-accent"},t.title),
      h("button",{type:"button","aria-label":"关闭标签 "+t.title,onClick:()=>close(t),className:"px-1 opacity-0 group-hover:opacity-100 focus:opacity-100"},"×"))));
}
