import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as A} from "./sciauto-button-primitive.js";
import {i as Desc,o as Header,r as Body,s as Title,t as Dialog} from "./dialog-BEGGaoOE.js";
import {t as I} from "./HugeiconsIcon-DCG0XTol.js";
import {t as W} from "./spinner-B9rM7y48.js";
import {i as oe} from "./toast-B5mnXQ4f.js";

import {allIcon as $e} from "./sciauto-lab-taxonomy.js";
import {EcosystemHubPanel} from "./sciauto-ecosystem-manager.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const React=react(),K=jsx(),h=React.createElement;
const FA=()=>"安装",KA=()=>"已安装",tk=()=>"上传技能包",fk=()=>"选择文件",Ck=()=>"选择 .zip 技能包，解析后确认安装。";
/* ORIGINAL_PACKAGE */

function encoded(file){
  if(file.size>8*1024*1024)throw Error("技能包超过 8 MiB");
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.onerror=()=>reject(Error("不能读取所选文件"));
    reader.readAsDataURL(file);
  });
}

function useCandidate(project,request,prefix){
  const [selected,set]=React.useState(null),[error,fail]=React.useState(""),current=React.useRef(null);
  React.useEffect(()=>()=>current.current?.abort(),[]);
  async function choose(file){
    current.current?.abort();
    const controller=new AbortController();
    current.current=controller;set(null);fail("");
    try{
      const archive=await encoded(file);
      if(controller.signal.aborted)return;
      const info=await request(prefix+"skill-inspect",{project,archive},controller.signal);
      if(!controller.signal.aborted)set({...info,archive,fileName:file.name});
    }catch(e){if(!controller.signal.aborted)fail(e.message);}
  }
  return {selected,error,fail,choose};
}

function useInstallation(project,request,candidate,onInstalled,prefix){
  const sending=React.useRef(false);
  const [busy,setBusy]=React.useState(false),[done,setDone]=React.useState("");
  async function install(){
    const selected=candidate.selected;
    if(sending.current||!selected)return;
    sending.current=true;setBusy(true);
    try{
      const result=await request(prefix+"skill-install",{project,archive:selected.archive,ticket:selected.ticket});
      setDone(result.slug);onInstalled();
    }catch(error){candidate.fail(error.message);}
    finally{sending.current=false;setBusy(false);}
  }
  function choose(file){if(!sending.current){setDone("");candidate.choose(file);}}
  return {busy,done,install,choose};
}

export function SkillOrigin({origin}){
  if(!origin)return null;
  return h("section",{"aria-label":"GitHub 安装来源",className:"space-y-1 text-xs break-all text-muted-foreground"},
    h("p",null,"GitHub · "+origin.repository),h("p",null,"提交 "+origin.commit),
    h("p",null,"子目录 "+(origin.directory||"/")),
    h("details",null,h("summary",null,"安装时的文件清单"),origin.files.map(row=>h("p",{key:row.path},row.path+" · "+row.size+" B · "+row.sha256))));
}

function RepositoryPreview({candidate,installed,busy,install}){
  if(!candidate)return null;
  return h("div",{className:"space-y-2"},h(SkillOrigin,{origin:candidate.origin}),
    h(WV,{name:candidate.name,description:candidate.description,meta:candidate.files+" 个文件 · "+candidate.totalBytes+" B",
      installed:installed.some(s=>s.slug===candidate.slug),busy,disabled:busy,onInstall:install}));
}

function RepositorySkill({project,request,installed,onInstalled,busy,lock,zipBusy}){
  const [url,setUrl]=React.useState(""),[listing,setListing]=React.useState(null),[candidate,preview]=React.useState(null);
  const [error,fail]=React.useState(""),guard=React.useRef(false);
  async function run(fn){
    if(guard.current)return;
    guard.current=true;lock(true);fail("");
    try{await fn();}catch(e){fail(e.message);}finally{guard.current=false;lock(false);}
  }
  function edit(value){setUrl(value);setListing(null);preview(null);fail("");}
  async function inspect(directory){preview(null);preview(await request("github-skill-preview",{project,url:url.trim(),directory}));}
  async function list(){preview(null);setListing(null);const result=await request("github-skills",{project,url:url.trim()});setListing(result);}
  async function install(){await request("github-skill-install",{project,url:url.trim(),directory:candidate.origin.directory,ticket:candidate.ticket});onInstalled();}
  return h("fieldset",{disabled:busy||zipBusy,className:"space-y-2 border-b border-border/50 pb-4"},
    h(GV,{icon:$e,title:"从 GitHub 引入"}),
    h("div",{className:"flex gap-2"},h("input",{"aria-label":"固定提交的 GitHub 链接",value:url,placeholder:"https://github.com/owner/repo/tree/<commit>",onChange:e=>edit(e.target.value),className:"min-w-0 flex-1 rounded-md border px-2 font-mono text-[13px]"}),
      h(A,{type:"button",variant:"outline",disabled:!url.trim(),onClick:()=>run(list)},"读取仓库")),
    listing&&h(RepositoryDirectories,{listing,choose:dir=>run(()=>inspect(dir))}),
    h(RepositoryPreview,{candidate,installed,busy,install:()=>run(install)}),error&&h("p",{role:"alert",className:"text-xs text-destructive"},error));
}
function RepositoryDirectories({listing,choose}){
  if(!listing.directories.length)return h("p",{role:"status"},"该目录没有找到 SKILL.md");
  return h("label",{className:"flex items-center gap-2 text-sm"},"技能子目录",
    h(StudioSelect,{"aria-label":"技能子目录",defaultValue:"",onChange:e=>choose(e.target.value.slice(1))},
      h("option",{value:"",disabled:true},"选择子目录"),listing.directories.map(dir=>h("option",{key:dir,value:"/"+dir},dir||"/"))));
}

function uploadStatus(host,selected,done,installed){
  if(!selected||done===selected.slug)return {};
  if(host)return {updating:selected.replaces};
  return {occupied:installed.some(skill=>skill.slug===selected.slug)};
}
function destination(host,title){
  return host?{prefix:"host-",label:"当前主机的工程均可使用。工程同名技能优先。"}:{prefix:"",label:"安装到工程「"+title+"」"};
}
export function AddSkill({project,title,request,installed:catalog,onInstalled,onClose,host=false}){
  const installed=catalog.filter(skill=>skill.scope!=="host");
  const {prefix,label}=destination(host,title),candidate=useCandidate(project,request,prefix),w=React.useRef(null);
  const state=useInstallation(project,request,candidate,onInstalled,prefix);
  const [repoBusy,lockRepo]=React.useState(false),[ecoMode,setEcoMode]=React.useState(false),busy=repoBusy||state.busy;
  const T=candidate.selected,D=candidate.error,ee={isPending:busy},te=null,le=slug=>state.done===slug;
  const {occupied,updating}=uploadStatus(host,T,state.done,installed),f=!(occupied||busy);
  const fe=state.choose,de=state.install;
  return h(Dialog,{open:true,onOpenChange:open=>{if(!open&&!busy)onClose();}},
    h(Body,{className:ecoMode?"sm:max-w-4xl":"sm:max-w-xl"},h(Header,null,h(Title,null,"添加与新建技能 / 扩展"),h(Desc,null,label),
      h("div",{className:"pt-1"},h(A,{type:"button",size:"sm",variant:"outline","data-toggle-addskill-ecohub":"true",onClick:()=>setEcoMode(v=>!v)},ecoMode?"返回经典 ZIP / GitHub 单包导入":"打开跨端生态发现 · 复合插件 · 在线新建"))),
      ecoMode?h(EcosystemHubPanel,{project:project?{id:project,title}:null,request,writable:true,onMutated:onInstalled}):
      h(React.Fragment,null,
        updating&&h("p",{role:"status"},"确认安装将替换主机上的同名版本"),
        !host&&h(RepositorySkill,{project,request,installed,onInstalled,busy:repoBusy,lock:lockRepo,zipBusy:state.busy}),
        /* UPLOAD_SECTION */,
        occupied&&h("p",{role:"status",className:"text-sm text-muted-foreground"},"已存在同名技能"))));
}
