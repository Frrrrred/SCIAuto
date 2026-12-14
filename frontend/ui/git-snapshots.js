import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {DiffBody} from "./sciauto-original-diff.js";
import {GitDiffEditor} from "./GitDiffEditor-DG3IGJxh.js";
import {TimeTravelDrawer} from "./checkpoint-history.js";
export {TimeTravelDrawer};
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const action=(label,fn,disabled=false)=>h(Button,{type:"button",size:"sm",variant:"outline",onClick:fn,disabled},label);
function useRead(fetch){
  const [response,set]=R.useState(null);
  R.useEffect(()=>{
    if(!fetch)return;
    let active=true;
    fetch().then(value=>{if(active)set({fetch,value});},error=>{if(active)set({fetch,error:error.message});});
    return ()=>{active=false;};
  },[fetch]);
  return response?.fetch===fetch?response:{};
}
function Version({value,label}){
  return h("details",null,h("summary",null,label),h("code",{"data-version-sha":value.sha},value.sha||value.oid||({missing:"该版本没有此文件",directory:"目录"}[value.kind]??value.kind)),
    value.kind==="text"&&h("pre",{className:"overflow-auto whitespace-pre-wrap"},value.text));
}
function Lines({diff}){
  const [limit,more]=R.useState(200);
  return h(R.Fragment,null,h(DiffBody,{lines:diff.lines.slice(0,limit)}),
    diff.lines.length>limit&&action("显示更多行",()=>more(limit+200)));
}
function TextDiff({path,value}){
  const [split,setSplit]=R.useState(false);
  return h(R.Fragment,null,h("p",{"data-patch-count":true},"新增 "+value.diff.added+" 行，删除 "+value.diff.removed+" 行"),
    action(split?"逐行比较":"并排比较",()=>setSplit(!split)),
    split?h("div",{style:{height:"45vh"}},h(GitDiffEditor,{original:value.before.text||"",modified:value.after.text||"",fileName:path,sideBySide:true,hideUnchanged:false})):
      h(Lines,{diff:value.diff}));
}
function Patch({path,load,close}){
  const fetch=R.useCallback(()=>load(path),[load,path]),{value,error}=useRead(fetch);
  return h("dialog",{ref:n=>{if(n&&!n.open)n.showModal();},"aria-label":"文件补丁",onCancel:close,
    className:"m-auto max-h-[85vh] w-[80vw] overflow-auto rounded-xl border bg-background p-4 text-foreground"},
    h("header",{className:"flex items-center justify-between gap-2"},h("h2",null,path),action("关闭补丁",close)),
    error&&h("p",{role:"alert"},error),value&&h(R.Fragment,null,
      h(Version,{label:"比较前",value:value.before}),h(Version,{label:"比较后",value:value.after}),
      value.notice?h("p",{role:"status"},value.notice):h(TextDiff,{value,path})));
}
function Files({load}){
  const fetch=R.useCallback(()=>load(""),[load]),{value,error}=useRead(fetch),[path,open]=R.useState("");
  return h("div",{"aria-label":"比较文件"},error&&h("p",{role:"alert"},error),value&&h(R.Fragment,null,
    value.revision&&h("p",null,(value.base?"第一父提交 "+value.base.slice(0,10):"空树")+" → "+value.revision.slice(0,10)),
    value.paths.length===0&&h("p",null,"没有变更文件"),h("ul",null,value.paths.map(name=>
    h("li",{key:name},action(name,()=>open(name)))))),path&&h(Patch,{key:path,path,load,close:()=>open("")}));
}
export function CommitFiles({revision,inspect}){
  const [open,toggle]=R.useState(false),load=R.useCallback(path=>inspect(revision,path),[inspect,revision]);
  return h(R.Fragment,null,action(open?"收起提交文件":"查看提交补丁",()=>toggle(!open)),open&&h(Files,{load}));
}
function Choice({label,rows,value,select,empty}){
  return h("label",{className:"block"},label,h(StudioSelect,{"aria-label":label,className:"ml-2 max-w-full",value,onChange:e=>select(e.target.value)},
    h("option",{value:""},empty),rows.map(s=>h("option",{key:s.id,value:s.id},s.created+" UTC · "+s.id.slice(0,10)))));
}

export function Snapshots({project,chat,request,canSave,canRewind=canSave,hasGitRepo=true}){
  const [right,choose]=R.useState(""),[left,select]=R.useState(""),[rev,refresh]=R.useState(0);
  const [busy,lock]=R.useState(false),[error,fail]=R.useState("");
  const list=R.useCallback(()=>hasGitRepo?request("git-snapshots",{project,chat}):Promise.resolve([]),[project,chat,request,rev,hasGitRepo]);
  const rows=useRead(list);
  const load=R.useCallback(path=>request("git-compare",{project,chat,right,left,path}),[project,chat,request,right,left]);
  async function capture(){
    lock(true);fail("");
    try{const data=await request("git-capture",{project,chat});choose(data.id);select("");refresh(n=>n+1);}
    catch(e){fail(e.message);}
    finally{lock(false);}
  }
  return h(R.Fragment,null,
    h(TimeTravelDrawer,{project,chat,request,canSave:canRewind,onRewound:res=>{if(res.activeChat)location.assign("/project/"+encodeURIComponent(project)+"/chat/"+encodeURIComponent(res.activeChat));}}),
    hasGitRepo&&h("section",{"aria-label":"会话快照",className:"space-y-1.5 rounded-xl border bg-background/50 p-3 text-xs"},
      h("div",{className:"flex items-center justify-between gap-2"},h("strong",{className:"text-foreground"},"Git 工作区快照"),action("保存工作区快照",capture,busy||!canSave)),
      (error||rows.error)&&h("p",{role:"alert"},error||rows.error),
      rows.value&&rows.value.length>0&&h(R.Fragment,null,h(Choice,{label:"查看快照",rows:rows.value,value:right,select:choose,empty:"选择快照"}),
        right&&h(Choice,{label:"比较基准",rows:rows.value,value:left,select,empty:"该快照的 HEAD"}),
        right&&h(Files,{key:right+left,load}))));
}
