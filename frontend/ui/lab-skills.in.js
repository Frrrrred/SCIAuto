import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as u,r as l} from "./sciauto-button-primitive.js";
import {i as d,r as f,t as ee} from "./empty-CSRLAyuh.js";
import {t as b} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Be} from "./card-DxDc9zUB.js";
import {t as Ae} from "./spinner-B9rM7y48.js";
import {b as y} from "./select-D0WNNTAV.js";
import {t as Ce} from "./Search01Icon-uevAzKav.js";
import {a as pe,d as me,f as he,i as ge,l as _e,n as ve,o as ye,t as be,u as xe} from "./sidebar-dwq0w3K0.js";
import {a as je,h as Me,n as Ne,r as Pe,t as Fe,u as Ie} from "./dropdown-menu-Dargi7P8.js";
import {i as Le,n as Re,t as ze} from "./input-group-CvADRNpq.js";
import {i as Desc,o as Header,r as DialogBody,s as Title,t as Dialog} from "./dialog-BEGGaoOE.js";
import {t as Badge} from "./badge-BQ9sEQhJ.js";
import {t as FileIcon} from "./CheckListIcon-BvuMuQeM.js";
import {FileTabs} from "./sciauto-file-tabs.js";
import {AddSkill} from "./sciauto-skill-install.js";
import {EcosystemHubPanel} from "./sciauto-ecosystem-manager.js";
import {useRead} from "./sciauto-use-read.js";
import {t as PlusIcon} from "./PlusSignIcon-CwG3nxfu.js";
import {groups as de,domains as z,stages as ue,icon as N,domain as H,allIcon as le} from "./sciauto-lab-taxonomy.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const Z=react(),Q=jsx(),h=Z.createElement,p=FileIcon,r=e=>e.label,S=()=>"必需";
const us=new Set(ue.map(s=>s.id)),ds=e=>e.stages.filter(stage=>us.has(stage));
/* CHINESE_LABELS */
/* BROWSER_LAYOUT */
export {Zo as ResourceLayout,Qo as ResourceFilter};
/* DETAIL_ROW */
const K=Q;
const fName=skill=>skill.label, RS=()=>"必需",YS=()=>"工程技能";
const AT=()=>"作者",VT=()=>"许可证",Bw=()=>"版本",Zw=()=>"命令",QT=()=>"示例提示词",Ue="code";
function at({text}){return h("p",{className:"rounded-xl bg-muted px-3 py-2 text-sm"},text);}
/* DETAIL_PRESENTERS */

function openCard(event,open){
  if(event.target===event.currentTarget && ["Enter"," "].includes(event.key)){event.preventDefault();open();}
}

export {useRead};

export function ProjectSelect({projects,project,onChange}){
  return h(StudioSelect,{"aria-label":"技能所属工程",value:project,className:"max-w-48 rounded-lg border bg-background px-2 py-1 text-sm",
    onChange:e=>onChange(e.target.value)},!project&&h("option",{value:""},"选择工程"),projects.map(p=>h("option",{key:p.id,value:p.id},p.title)));
}

const SkillHandoff=Z.createContext(null);
export function SkillTab({projects,initialProject,request,onViewChange,onUse}){
  const [picked,choose]=Z.useState(()=>initialProject||sessionStorage.getItem("sciauto.lab.project")||"");
  const project=projects.find(p=>p.id===picked)?.id||(!initialProject&&projects.length===1?projects[0].id:"");
  const select=value=>{choose(value);sessionStorage.setItem("sciauto.lab.project",value);};
  const send=skill=>onUse({project,skill:skill.slug,stamp:skill.stamp});
  return h(SkillHandoff.Provider,{value:onUse&&send},h(Browser,{key:project,project,title:projects.find(p=>p.id===project)?.title,request,onViewChange,selector:h(ProjectSelect,{projects,project,onChange:select})}));
}

function Browser({project,title,request,onViewChange:e,selector}){
  const [revision,refresh]=Z.useReducer(v=>v+1,0),[adding,setAdding]=Z.useState(false),[hubOpen,setHubOpen]=Z.useState(false);
  const i=useRead(request,"lab-catalog",project?{project}:null,revision),O=i.data?.items??[],a=false,j=null;
  const [l,hView]=Z.useState("all"),[g,_]=Z.useState(""),[v,te]=Z.useState([]),[ne,y]=Z.useState(null);
  const h=hView,
    /* ORIGINAL_LIST */
    selected=O.find(item=>item.slug===ne);
  const actions=Z.createElement("div",{className:"flex flex-wrap items-center gap-2"},selector,Z.createElement(u,{variant:"outline","data-open-ecosystem-hub":"true",onClick:()=>setHubOpen(o=>!o)},hubOpen?"收起扩展中心":"扩展中心（发现 · 插件 · MCP · 新建）"),i.data?.canInstall&&Z.createElement(u,{onClick:()=>setAdding(true)},Z.createElement(b,{icon:PlusIcon,"data-icon":"inline-start"}),"添加技能"));
  return Z.createElement(Z.Fragment,null,adding&&Z.createElement(AddSkill,{project,title,request,installed:O,onInstalled:refresh,onClose:()=>setAdding(false)}),hubOpen&&Z.createElement("div",{className:"px-4 pt-3"},Z.createElement(EcosystemHubPanel,{project:project?{id:project,title}:null,request,writable:Boolean(i.data?.canInstall??true),onMutated:refresh})),Z.createElement(Zo,{nav:R,view:l,onSelect:B,query:g,onQueryChange:_,placeholder:xt(),actions,
    filter:Z.createElement(Qo,{label:en(),clearLabel:fn(),options:ue,selected:v,onChange:te}),
    children:project?G():W("选择工程以查看已安装的技能")}),
    selected&&Z.createElement(Details,{key:selected.stamp,skill:selected,project,request,close:()=>y(null)}));
}

export function Details({skill,project,request,close}){
  const fn=Dialog,un=DialogBody,ln=Header,dn=Title,cn=Desc,I=b,rt=N,Fn=Badge,W=Ae,XV=Contents;
  const scope={project,slug:skill.slug,stamp:skill.stamp},c=useRead(request,"lab-detail",scope);
  const e=skill,d=Z.useRef(null),i=open=>{if(!open)close();};
  return originalDetailDialog();
}

function Status({result}){
  return h("p",{role:"status",className:"py-8 text-center text-sm text-muted-foreground"},result.error||"正在读取…");
}

function Overview({skill,detail}){
  const send=Z.useContext(SkillHandoff),[error,tell]=Z.useState("");
  async function use(){try{tell(await send(skill)||"");}catch(e){tell(e.message);}}
  const data={...detail,rev:detail.version||"未提供",license:detail.license||"未提供",prompts:detail.example?[detail.example]:[]};
  return h("div",{className:"min-w-0 flex-1 overflow-y-auto"},h(ZV,{detail:data,skill}),
    send&&h(u,{onClick:use,variant:"outline"},"在工程会话中使用"),error&&h("p",{role:"alert"},error));
}

function Tree({detail,folder,select}){
  const [opened,set]=Z.useState({});
  return detail.files.filter(f=>f.path.slice(0,f.path.lastIndexOf("/"))===folder).map(f=>
    h(Z.Fragment,{key:f.path},h("button",{type:"button",className:"block w-full truncate rounded-lg px-2 py-1 text-left text-sm hover:bg-accent",
      "aria-expanded":f.directory?!!opened[f.path]:undefined,onClick:()=>f.directory?set(values=>({...values,[f.path]:!values[f.path]})):select(f)},
      f.directory?(opened[f.path]?"▾ ":"▸ "):"",f.name),
    f.directory&&opened[f.path]&&h("div",{className:"pl-3"},h(Tree,{detail,folder:f.path,select}))));
}

function FileBody({item,scope,request}){
  const result=useRead(request,"lab-file",{...scope,item});
  if(!result.data)return h(Status,{result});
  const file=result.data;
  if(file.kind==="image")return h("img",{src:"data:"+file.mime+";base64,"+file.base64,alt:item.name,className:"max-w-full"});
  if(file.kind!=="text")return h("p",null,"此文件可在主机页查看或下载。");
  return h(Z.Fragment,null,file.truncated&&h("p",{role:"status"},"仅显示前 64 KiB"),h("pre",{className:"whitespace-pre-wrap break-words text-sm"},file.text));
}

function Contents({detail,skill,scope,request}){
  const state=JV(),item=detail.files.find(f=>f.path===state.active);
  const tabs=state.open.map(id=>({id,label:id.split("/").pop(),icon:FileIcon}));
  return h("div",{className:"flex h-full gap-4"},h("aside",{className:"-ml-2.5 flex w-60 shrink-0 flex-col gap-0.5 overflow-y-auto border-r border-border/50 pr-3",style:{maxWidth:"32%"}},
    h("button",{type:"button",className:"flex h-7 w-full items-center gap-1.5 rounded-xl px-2.5 text-left text-[13px] font-medium hover:bg-sidebar-accent",onClick:()=>state.activate(null)},"概览"),
    h(Tree,{detail,folder:detail.root,select:file=>state.show(file.path)}),detail.truncated&&h("span",null,"仅列出前 512 项")),
    item?h("section",{className:"min-w-0 flex-1 overflow-auto"},h(FileTabs,{tabs,active:item.path,onActivate:state.activate,onClose:state.close,onCloseMany:state.closeMany}),
      h(FileBody,{key:item.ticket,item,scope,request})):h(Overview,{detail,skill}));
}
