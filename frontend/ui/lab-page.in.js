import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {i as h,n as g,r as _,t as v} from "./tabs-Dv22XLgw.js";
import {SkillTab,ResourceLayout as Zo,ResourceFilter as Qo} from "./sciauto-lab-skills.js";
import {resources as P,searchResources as W,resourceKey as I,resourceGroup as M,resourceMention as j,examplesByKey as Xo,ResourceCard as ls,localized as A,resourceKind as G,ResourceLogo as $o} from "./sciauto-lab-resources.js";
import {resourceDomains as V,resourceCategories as F} from "./sciauto-lab-taxonomy.js";
import {i as d,r as f,t as ee} from "./empty-CSRLAyuh.js";
import {t as u} from "./sciauto-button-primitive.js";
import {t as b} from "./HugeiconsIcon-DCG0XTol.js";
import {t as O} from "./ArrowRight01Icon-CpyfVR64.js";
import {t as fe} from "./Layers01Icon-DFfx8VMx.js";
const React=react(), Q=jsx(), K=["software","data","model"];
const R={software:{label:()=>"软件与工具"},data:{label:()=>"内置数据库"},model:{label:()=>"预训练模型"}};
const fr=()=>"实验室",$e=()=>"技能",ut=()=>"浏览当前工程已安装的技能及其文件。",
  Cr=()=>"浏览实验室资源。";
import {a as we,i as Te,o as Ee,r as De,s as Oe,t as ke} from "./dialog-BEGGaoOE.js";
import {r as classes} from "./sciauto-button-primitive.js";
import {re as parseExample} from "./sciauto-mention-text.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
function CopyExample({text}){
  const [notice,set]=React.useState("");
  return Q.jsxs(React.Fragment,{children:[Q.jsx(u,{variant:"ghost",size:"xs",onClick:async()=>{
    try{await navigator.clipboard.writeText(text);set("已复制");}catch{set("请选中案例文字后复制");}
  },children:"复制案例"}),notice&&Q.jsx("span",{role:"status",children:notice})]});
}
/* ORIGINAL_RESOURCE_DETAIL */
const Z=React,ne=()=>"全部",te=()=>"没有匹配的条目";
/* ORIGINAL_RESOURCE_BROWSER */
function currentTab(){
  const value=new URLSearchParams(location.search).get("tab");
  return K.includes(value)?value:"skills";
}
export function Laboratory({projects,initialProject,request,onUse}){
  const [t,setTab]=React.useState(currentTab),r=React.useRef(null),i=React.useRef(null);
  function changeTab(value){
    const url=new URL(location.href);
    if(value==="skills")url.searchParams.delete("tab");
    else url.searchParams.set("tab",value);
    history.replaceState(history.state,"",url);
    setTab(value);
  }
  const a=()=>{
    const delta=i.current.getBoundingClientRect().bottom-r.current.getBoundingClientRect().top;
    if(delta<0)r.current.scrollBy({top:delta});
  };
/* ORIGINAL_TABS */
