import {n as react} from "./sciauto-jsx-runtime.js";
import {BranchTitle,graph,CommitLine,tree} from "./sciauto-git-original.js";
import {Snapshots,CommitFiles} from "./sciauto-git-snapshots.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const branchLabel=name=>name.replace(/^refs\/(?:heads|tags|remotes)\//,"");
const conflicts=new Set(["DD","AU","UD","UA","DU","AA","UU"]);
function useHistory(project,request){
  const [scope,setScope]=R.useState("auto"),[data,store]=R.useState(null),[busy,lock]=R.useState(true),[error,fail]=R.useState("");
  const seq=R.useRef(0);
  async function fetchView(append=false){
    const id=++seq.current;
    lock(true);fail("");
    try{
      const skip=append?data.commits.length:0,anchor=append?data.anchor:"";
      const page=await request("git-view",{project,scope,skip,anchor});
      if(id===seq.current)store(append?{...data,hasMore:page.hasMore,commits:data.commits.concat(page.commits)}:page);
    }catch(e){if(id===seq.current){store(null);fail(e.message);}}
    finally{if(id===seq.current)lock(false);}
  }
  R.useEffect(()=>{fetchView();return ()=>{seq.current++;};},[project,scope]);
  function choose(value){
    if(value===scope)return;
    seq.current++;store(null);lock(true);setScope(value);
  }
  return {scope,choose,data,busy,error,fetchView};
}
function FileRow({change}){
  const name=change.from?change.from+" → "+change.path:change.path;
  return h("li",{"data-path":change.path,className:"flex min-w-0 items-center gap-2 px-2.5 py-1 text-[13px]"},
    h("span",{title:name,className:"min-w-0 flex-1 break-all"},name),
    h("code",{title:"暂存区 / 工作区","aria-label":"Git 状态",className:"whitespace-pre font-mono"},change.xy));
}
function TreeNode({node}){
  if(node.kind==="file")return h(FileRow,{change:node.change});
  return h("li",null,h("details",{open:true},h("summary",null,node.name),
    h("ul",{className:"pl-3"},node.children.map(n=>h(TreeNode,{key:n.path||n.change.path,node:n})))));
}
function Files({changes}){
  const [style,setStyle]=R.useState("list"),[query,search]=R.useState("");
  const matches=changes.filter(c=>c.path.toLowerCase().includes(query.toLowerCase()));
  const rows=matches.filter(c=>!conflicts.has(c.xy)),issues=matches.filter(c=>conflicts.has(c.xy));
  return h("section",{"aria-label":"工作区更改",className:"border-b p-2"},h("div",{className:"flex items-center gap-2"},
    h("strong",{className:"flex-1"},"工作区更改 · "+changes.length),
    h("button",{type:"button",onClick:()=>setStyle(style==="list"?"tree":"list")},style==="list"?"树状视图":"列表视图")),
    (changes.length>10||query)&&h("input",{"aria-label":"筛选文件",value:query,onChange:e=>search(e.target.value)}),
    query&&h("button",{type:"button",onClick:()=>search(""),"aria-label":"清除文件筛选"},"清除筛选"),
    !changes.length&&h("p",null,"工作区干净"),
    !!issues.length&&h("section",{"aria-label":"合并冲突"},h("strong",null,"合并冲突"),h("ul",null,issues.map(c=>h(FileRow,{key:c.path,change:c})))) ,
    h("ul",null,style==="list"?rows.map(c=>h(FileRow,{key:c.path,change:c})):tree(rows).map(n=>h(TreeNode,{key:n.path||n.change.path,node:n}))));
}
function Commit({row,inspect}){
  const [expanded,toggle]=R.useState(false),c=row.commit;
  return h("li",{"data-commit":c.hash},h("button",{type:"button","aria-expanded":expanded,onClick:()=>toggle(!expanded),
    className:"flex w-full items-center gap-1.5 rounded-xl px-2 text-left text-[13px]"},
    h(CommitLine,{row,expanded}),h("span",{className:"min-w-0 flex-1 truncate",title:c.message},c.message),
    h("span",{className:"truncate text-xs text-muted-foreground"},c.author)),
    expanded&&h("div",{className:"space-y-1 break-all pl-5 text-xs"},h("code",null,c.hash),h("p",null,c.date),
      h("p",null,c.refs.map(branchLabel).join(" · ")),c.parents.length?c.parents.map((p,i)=>h("div",{key:i,"data-parent":p},"父提交 "+(i+1)+" · "+p)):h("div",null,"根提交"),h(CommitFiles,{revision:c.hash,inspect})));
}
function History({view,inspect}){
  const {scope,choose,data,busy,fetchView}=view;
  const head={...data.head,ref:data.head.branch?"refs/heads/"+data.head.branch:null};
  const rows=graph({commits:data.commits,head,allRefs:scope==="all"});
  return h("section",{"aria-label":"提交历史",className:"p-2"},h("div",{className:"flex items-center justify-between gap-2"},
    h("strong",null,"提交历史"),h(StudioSelect,{"aria-label":"历史范围",value:scope,onChange:e=>choose(e.target.value)},
    h("option",{value:"auto"},"当前分支"),h("option",{value:"all"},"全部引用"),
    data.branches.map(b=>h("option",{key:b.ref,value:b.ref},branchLabel(b.ref))))),
    !rows.length&&h("p",null,"尚无提交"),h("ol",null,rows.map(row=>h(Commit,{row,key:row.id,inspect}))),
    data.hasMore&&h("button",{type:"button",disabled:busy,onClick:()=>fetchView(true)},"加载更多提交"));
}
function PanelNotice({view}){
  const {busy,error,data,scope,choose,fetchView}=view;
  return h(R.Fragment,null,error&&h("p",{role:"alert"},error),
    error&&scope!=="auto"&&h("button",{type:"button",onClick:()=>choose("auto")},"返回当前分支"),
    !data?.repo&&h("div",{className:"flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed bg-muted/25 px-3 py-2 text-xs text-muted-foreground"},
      h("span",null,error?"Git 检测失败":!busy&&data?.repo===false?"当前工程未初始化 Git 仓库 · 已启用本地 CAS 检查点":"正在检测 Git 仓库状态…"),
      h("button",{type:"button",disabled:busy,onClick:()=>fetchView()},"刷新 Git")));
}
export function GitPanel({project,chat,writable,request,close,embedded=false}){
  const view=useHistory(project,request),{data,busy,fetchView}=view;
  const inspect=R.useCallback((revision,path)=>request("git-commit-version",{project,chat,revision,path}),[project,chat,request]);
  const containerCls=embedded
    ? "flex h-full w-full min-w-0 flex-1 flex-col gap-2 overflow-auto rounded-2xl border bg-card/35 p-2.5 text-sm"
    : "flex h-full w-96 max-w-[52%] shrink-0 flex-col overflow-auto border-l bg-background text-sm";
  return h("aside",{"aria-label":"Git 版本控制",className:containerCls},
    h("div",{className:embedded?"flex items-center justify-between border-b pb-2 px-1":"flex items-center justify-between border-b px-3 py-2"},
      h("strong",{className:"text-xs font-semibold tracking-tight"},embedded?"版本检查点与 Git":"Git"),
      h("button",{type:"button","aria-label":"关闭 Git",onClick:close},"×")),
    h(Snapshots,{project,chat,request,canSave:writable&&data?.repo,canRewind:writable,hasGitRepo:data?.repo===true}),
    h(PanelNotice,{view}),
    data?.repo&&h(R.Fragment,null,h(BranchTitle,{snapshot:data,refresh:()=>fetchView(),refreshing:busy}),
      h(Files,{changes:data.changes}),h(History,{view,inspect})));
}
