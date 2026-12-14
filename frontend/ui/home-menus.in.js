import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {a as Tn,f as Dn,m as An,p as Mn} from "./dropdown-menu-Dargi7P8.js";
import {i as Pe,n as Fe,t as Ie} from "./tooltip-uef2cZUf.js";
import {n as zt,i as Lt,s as Ht,l as Rt,r as Vt} from "./sciauto-command.js";
import {t as S} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Xt} from "./Search01Icon-uevAzKav.js";
import {t as qt} from "./LaptopIcon-bfM_4rhY.js";
import {t as it} from "./SparklesIcon-DTZnteLJ.js";
import {t as Ot} from "./CheckListIcon-BvuMuQeM.js";
import {t as Dt} from "./CloudServerIcon-BbICKu1v.js";
import {taskIcon as et,commands} from "./sciauto-editor.js";
const D=react(),O=jsx(),zn=it,E=it,BI=8;
const AI="h-7.5 gap-1.5 text-sm font-medium whitespace-nowrap",jI="ml-auto pl-3 text-xs font-normal text-muted-foreground!",Ke="flex-col items-start gap-0.5 py-2";
const Os=()=>"浏览全部任务",Lo=()=>"引用任务",ti=()=>"命令与技能",fi=()=>"浏览全部命令与技能",at=()=>"内置命令";
const C=()=>"自定义技能",ft=()=>"官方技能",pt=()=>"技能",as=()=>"读取失败",Jo=()=>"正在加载",Kt=()=>"加载更多";
const Ci=()=>"选择要插入的命令或工程技能",Pi=()=>"搜索命令与技能…",zs=()=>"选择要引用的任务",Xs=()=>"搜索任务…";
const ct=()=>it,Se=skill=>skill.label,RI=task=>task.title,zI=task=>task.projectTitle,De=host=>host.name;
const Context=D.createContext(null);
function Ee(_team,{query}){
  const {tasks}=D.useContext(Context);
  return {tasks:tasks.filter(t=>t.title.toLowerCase().includes(query.toLowerCase())),list:{hasNextPage:false}};
}
function Oe(){return {data:D.useContext(Context).hosts};}
/* ORIGINAL_MENUS */
const meaning={compact:["压缩上下文","整理已有上下文"],goal:["任务目标","为任务设定目标"]};
export function HomeMenus({tasks,host,skills,pick,children}){
  const [browser,open]=D.useState("");
  const context={tasks,hosts:[{id:"local",kind:"local",name:host}]};
  const catalog={official:[],officialStatus:"没有已启用的官方技能",custom:skills,customStatus:"没有已启用的工程技能",
    commands:commands.map(c=>({...c,name:()=>meaning[c.slug]?.[0]??("/"+c.slug),
      description:()=>meaning[c.slug]?.[1]??("/"+c.slug)}))};
  const actions={catalog,onPickCommand:slug=>pick({kind:"command",slug}),onPickSkill:s=>pick({...s,kind:"skill"})};
  const reference={onPick:t=>pick({kind:"conversation",id:t.id,label:t.title})};
  return O.jsxs(Context.Provider,{value:context,children:[children(O.jsxs(O.Fragment,{children:[
    O.jsx(VI,{...reference,onBrowse:()=>open("tasks")}),O.jsx(WI,{...actions,onBrowse:()=>open("skills")})]})),
    O.jsx(HI,{...reference,open:browser==="tasks",onOpenChange:up=>{if(!up)open("");}}),
    O.jsx(LI,{...actions,open:browser==="skills",onOpenChange:up=>{if(!up)open("");}})]});
}
