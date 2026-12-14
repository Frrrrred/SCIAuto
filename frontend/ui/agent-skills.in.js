import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {r as L,t as R} from "./sciauto-button-primitive.js";
import {i as Qn,o as $n,r as er,s as tr,t as nr} from "./dialog-BEGGaoOE.js";
import {t as U} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Cr} from "./spinner-B9rM7y48.js";
import {i as zr,n as Br,t as Hr} from "./input-group-CvADRNpq.js";
import {t as Tn} from "./Refresh04Icon-Dz62yKRq.js";
import {t as En} from "./Search01Icon-uevAzKav.js";
import {t as wn} from "./PlusSignIcon-CwG3nxfu.js";
import {icon as $t} from "./sciauto-lab-taxonomy.js";
import {Details,ProjectSelect,useRead} from "./sciauto-lab-skills.js";
import {AddSkill,SkillOrigin} from "./sciauto-skill-install.js";
import {Reply} from "./sciauto-conversation.js";
const Z=react(),Q=jsx(),h=Z.createElement,f=t=>t.label;
const RE=()=>"查看此工程已登记的技能及其使用指引。",OD=()=>"搜索技能",zn=()=>"刷新",Ot=()=>"添加技能";
const vO=()=>"暂无描述",zD=({query})=>"没有匹配「"+query+"」的技能",XD=()=>"此工程尚未登记技能";
const kO=()=>"文件",BO=()=>"体积",ZO=()=>"怎么用",ck=()=>"作用范围",yk=()=>"此技能登记在当前工程中。";
const Ak=()=>"手动指定",Vk=({slug})=>"在工程首页输入 / 并选择 "+slug+"。",Qk=()=>"技能指引";

function SkillTokenBudgetSummary({items,references=[],shadowed=[],preview}){
  if(!items?.length&&!references.length)return null;
  const indexed=items.filter(sk=>sk.cost);
  const total=indexed.reduce((sum,sk)=>sum+sk.cost.alwaysOnTokens,0);
  const extraCount=references.length+shadowed.length;
  return h("div",{"aria-label":"技能 Token 预算投影",className:"mb-2 space-y-1.5 rounded-xl border border-border/60 bg-muted/20 px-3 py-2.5 text-xs"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("span",{className:"font-medium text-foreground/90 tabular-nums"},`已就绪 ${items.length} 项技能 · 常驻目录估算 ${total.toLocaleString()} Token`),
      h("span",{className:"text-[11px] text-muted-foreground"},"正文与参考脚本按需装载")),
    extraCount>0&&h("details",{className:"text-[11px] text-muted-foreground"},
      h("summary",{className:"cursor-pointer select-none hover:text-foreground"},"依赖、缓存与同名覆盖来源（"+extraCount+"）"),
      h("div",{className:"mt-1.5 space-y-1"},
        [...references,...shadowed].map(row=>h("button",{type:"button",key:row.localDir,title:row.localDir,onClick:()=>preview(row),className:"block w-full truncate rounded-lg border border-border/40 bg-background/70 px-2 py-1 text-left hover:border-border hover:text-foreground"},row.name+" · "+
          (shadowed.includes(row)?"同名来源已覆盖":row.sourceKind==="plugin-cache"?"缓存，启用未确认":"仅供引用")+" · "+row.localDir)))));
}
function skillBadge(row){
  const c=row.cost;
  return h("span",{className:"text-xs text-muted-foreground tabular-nums","data-skill-cost":row.slug,
    title:[row.localDir||row.scope,c?.packIds?.join(", ")].filter(Boolean).join(" · ")},
    (row.localDir||row.scope)+" · "+(c?`触发约 ${c.onTriggerTokens} Token（正文 ${c.bodyTokens}，工具描述 ${c.schemaTokens}）`:"开销未核验"));
}

function fileButton(open){
  return h(R,{key:"files",size:"sm",variant:"outline",className:"ml-3",onClick:open},"查看包内文件");
}
function activate(event,open){
  if(["Enter"," "].includes(event.key)){event.preventDefault();open();}
}
function SkillInstructions({origin,...props}){
  return h(Z.Fragment,null,h(SkillOrigin,{origin}),h(Reply,props));
}
/* ORIGINAL_PARTS */

function List({project,selector,p,refresh:N,add:w,open:k}){
  const [v,y]=Z.useState(""), query=v.trim().toLowerCase();
  const items=p.data?.items??[], ee=items.filter(skill=>
    [skill.label,skill.slug,skill.description].some(value=>String(value??"").toLowerCase().includes(query))).map(skill=>({skill}));
  const ie=p.isPending,ae=ie||!project;
  /* ORIGINAL_LIST */
}

function SelectedSkill({selected,files,project,request,close,showFiles}){
  if(!selected)return null;
  if(files)return h(Details,{skill:selected,project,request,close:()=>showFiles(false)});
  return h(uQ,{project,request,skill:selected,onOpenChange:open=>{if(!open)close();},onFiles:()=>showFiles(true)});
}

function HostActions({catalog,open,remove}){
  const [pending,confirm]=Z.useState(null);
  if(!catalog?.canManageHost)return null;
  const rows=catalog.hostSkills;
  return h("details",{className:"text-sm","aria-label":"主机技能管理"},h("summary",null,"主机技能"),
    h(R,{type:"button",variant:"outline",onClick:open},"安装或更新主机技能"),
    rows.map(row=>h("div",{key:row.slug,className:"flex items-center gap-2"},
      h("span",null,row.label+" · "+(row.version||row.source.slice(0,12))),
      pending===row?h(Z.Fragment,null,h(R,{onClick:()=>{confirm(null);remove(row);}},"确认卸载"),h(R,{onClick:()=>confirm(null)},"取消")):
        h(R,{variant:"ghost",onClick:()=>confirm(row)},"卸载 "+row.slug))));
}
function ProjectSkills({project,title,request,selector}){
  const [revision,refresh]=Z.useReducer(n=>n+1,0),[selected,select]=Z.useState(null);
  const [files,showFiles]=Z.useState(false),[adding,add]=Z.useState(false);
  const catalog=useRead(request,"lab-catalog",project?{project}:null,revision);
  const close=()=>select(null);
  const [error,fail]=Z.useState("");
  async function remove(row){
    try{await request("host-skill-remove",{project,slug:row.slug,revision:row.revision});fail("");}
    catch(problem){fail(problem.message);}
    finally{refresh();}
  }
  const host=h(HostActions,{catalog:catalog.data,open:()=>add("host"),remove});
  const tokenSummary=h(SkillTokenBudgetSummary,{items:catalog.data?.items??[],references:catalog.data?.referenceSkills,shadowed:catalog.data?.shadowedSkills,preview:row=>{select(row);showFiles(true);}});
  return h(Z.Fragment,null,h(List,{project,p:catalog,selector:h(Z.Fragment,null,selector,tokenSummary,host),refresh,open:select,add}),error&&h("p",{role:"alert"},error),
    h(SelectedSkill,{selected,files,project,request,close,showFiles}),
    adding&&h(AddSkill,{project,title,request,host:adding==="host",installed:catalog.data?.items??[],onInstalled:refresh,onClose:()=>add(false)}));
}

export function AgentSkills({model}){
  const projects=model.nav.projects,preferred=model.selection.project||sessionStorage.getItem("sciauto.lab.project")||"";
  const [picked,choose]=Z.useState(preferred);
  const current=projects.find(p=>p.id===picked)||(projects.length===1?projects[0]:null);
  const project=current?.id||"";
  function change(value){choose(value);sessionStorage.setItem("sciauto.lab.project",value);}
  return h(ProjectSkills,{key:project,project,title:current?.title,request:model.request,
    selector:h(ProjectSelect,{projects,project,onChange:change})});
}
