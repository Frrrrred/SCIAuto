import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as Be} from "./card-DxDc9zUB.js";
import {t as u} from "./sciauto-button-primitive.js";
import {t as Icon} from "./HugeiconsIcon-DCG0XTol.js";
import {t as DefaultIcon} from "./Layers01Icon-DFfx8VMx.js";
const React=react(), Q=jsx(), h=React.createElement, pa=()=>"使用";
/* CATALOG */
/* RESOURCE_CARD */
function $o({resource:r}){
  const entry=Qp[W(r.category)+":"+r.id];
  if(!entry)return h(Icon,{icon:DefaultIcon,className:"size-8"});
  const [light,dark]=Array.isArray(entry)?entry:[entry,entry];
  return h("span",{className:"relative size-9 shrink-0"},h("img",{src:"/resource-logos/"+light+".webp",alt:"",loading:"lazy",className:"size-full object-contain dark:hidden"}),
    h("img",{src:"/resource-logos/"+dark+".webp",alt:"",loading:"lazy",className:"hidden size-full object-contain dark:block"}));
}
function mention(r){return "@["+W(r.category)+":"+r.id+"|"+r.name()+"]";}
const present=r=>({...r,name:()=>G(r.name,document.documentElement.lang),version:()=>G(r.version,document.documentElement.lang),summary:()=>G(r.summary,document.documentElement.lang)});
export const resources=q.map(present),searchResources=value=>Zp(value,document.documentElement.lang).map(present);
export const resourceKey=r=>W(r.category)+":"+r.id;
export const PAPER2AGENT_WORKFLOWS = [
  { id: "paper-code-joint", label: "论文 + 代码联合转换 (Skill + MCP)" },
  { id: "paper-to-skill", label: "论文 PDF/MD 转工程 Skill" },
  { id: "repo-to-mcp", label: "代码仓转已测本地 stdio MCP" },
];
export {ls as ResourceCard,Yp as resourceGroup,mention as resourceMention,Xo as examplesByKey};

export {G as localized,W as resourceKind,$o as ResourceLogo};
