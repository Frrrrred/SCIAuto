import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as Me} from "./sciauto-button-primitive.js";
import {t as en} from "./sciauto-model-icon.js";
import {useRead} from "./sciauto-use-read.js";
import {t as Menu,h as On,r as Content,f as Sub,m as SubTrigger,a as Item,p as SubContent,c as Group,l as Radio} from "./dropdown-menu-Dargi7P8.js";
import {PROSE_FONTS, RESPONSE_STYLES, readProseCraft, writeProseCraft, syncProseCraftDom} from "./sciauto-prose-craft.js";
import {resolveEffectivePreset} from "./sciauto-tool-permissions.js";
import {catalogModel,effortForModel} from "./chat-state.mjs";

const R=react(), O=jsx(), h=R.createElement;

export const SESSION_MODES = [
  ["research","科研（多轮工具）"],
  ["plan","只读规划（先审方案）"],
  ["quick","快速响应"],
  ["solo","单轮直答"],
  ["delegate","主从并行协同"],
];

export const UNIFIED_EFFORT_TIERS = [
  ["default","服务默认"],
  ["low","低"],
  ["medium","中"],
  ["high","高"],
  ["xhigh","极高"],
  ["max","极限"],
];

const PERMISSION_MENU_CHOICES = [
  ["inherit","沿用工程默认"],
  ["ask","谨慎询问 (Ask)"],
  ["auto_edit","受控自动编辑 (Auto-Edit)"],
  ["sandbox_auto","沙箱全自动 (Sandbox-Auto)"],
];

function Submenu({label,value,choices,change}){
  return h(Sub,null,h(SubTrigger,{"aria-label":label,className:"h-7.5 gap-1.5 whitespace-nowrap"},label,
    h("span",{className:"ml-auto max-w-36 truncate pl-3 text-xs font-normal text-muted-foreground"},choices.find(row=>row[0]===value)?.[1])),
    h(SubContent,{sideOffset:6},h(Group,{value,onValueChange:change},choices.map(([id,title,disabled])=>
      h(Radio,{key:id,value:id,"data-choice-id":id,closeOnClick:label==="评审配对"||label==="执行权限",disabled:!!disabled,"data-sciauto-tip":disabled?"当前连接未提供此能力":undefined},title)))));
}

function originalTrigger(ie,label,mode,reasoning,disabled,contextWin="",summary=""){
  const qt="会话选项";
  const w="";
  const on=summary;
  const rn=false,an=false, Zt=false,$t=false, Te=contextWin,QI="", $I="", oe=()=>false,sn="";
  return /* ORIGINAL_TRIGGER */;
}

function formatWindowBadge(win){
  if(!win)return "";
  const s=String(win).trim();
  if(/^\d+$/.test(s)){
    const n=Number(s);
    if(n>=1_000_000)return `${Number((n/1_000_000).toFixed(n%1_000_000===0?0:1))}M`;
    if(n>=1_000)return `${Math.round(n/1_000)}k`;
  }
  return s;
}

function windowDescription(items,id,telemetry){
  const item=items.find(row=>row.id===id);
  const win=formatWindowBadge(item?.window||item?.contextWindow);
  const used=Number(telemetry?.totalTokens||0);
  const base=win?`上下文上限 ${win}`:"上下文按所选模型动态分配";
  return used>0?`${base} · 已用 ${used.toLocaleString()} tok`:base;
}

function effortChoices(levels){
  if(!levels.length)return [["default","服务默认（当前模型固定）"]];
  return UNIFIED_EFFORT_TIERS.filter(([level])=>level==="default"||levels.includes(level));
}

function useCraft(){
  const [craft,setCraft]=R.useState(()=>syncProseCraftDom(readProseCraft()));
  R.useEffect(()=>{
    if(typeof window==="undefined")return;
    const onSync=()=>setCraft(syncProseCraftDom(readProseCraft()));
    window.addEventListener("sciauto-prose-craft-changed",onSync);
    return ()=>window.removeEventListener("sciauto-prose-craft-changed",onSync);
  },[]);
  return [craft,patch=>setCraft(writeProseCraft(patch))];
}

function displayMode(chat,mode){
  if(mode!=="research")return mode;
  return chat.delegateMode?"delegate":mode;
}

function applySetting(chat,name,value){
  const setter=chat["set"+name[0].toUpperCase()+name.slice(1)];
  if(typeof setter==="function")setter.call(chat,value);
  else chat[name]=value;
}

function useConfigure(chat,options){
  const current=R.useRef(null);
  R.useLayoutEffect(()=>{
    current.current={pending:false};
    return ()=>{current.current=null;};
  },[chat.scope?.project,chat.scope?.chat]);
  return async (key,value)=>{
    const active=current.current;
    if(chat.disabled||!active||active.pending)return;
    const mode=value==="delegate"?"research":value;
    const next={...options,[key]:key==="mode"?mode:value};
    active.pending=true;
    try{
      // Home settings are synchronous. ChatState reports failures via notice after act().
      const result=chat.configure(next);
      if(result?.then){
        await result;
        if(active!==current.current||chat.notice||chat.session.options?.[key]!==next[key])return;
      }
      if(key!=="mode")return;
      applySetting(chat,"delegateMode",value==="delegate");
      chat.notify?.();
    }catch(error){
      if(active===current.current){chat.notice=error.message||"会话选项保存失败";chat.notify?.();}
    }finally{active.pending=false;}
  };
}

function reviewerChoices(chat,items){
  const catalog=chat.catalog;
  const label=id=>items.find(m=>m.id===id)?.label||id;
  const auto=label(catalog?.version||catalog?.error?catalog?.reviewerModel:chat.session.reviewerModel);
  const saved=chat.session.reviewerPolicy;
  const desc=saved?.mode==="off"?"已关闭":label(saved?.model)||"自动推荐";
  return [
    ["inherit",`沿用会话设置（${desc}）`],
    ["auto",auto?`自动推荐（${auto}）`:"跟随工程推荐"],
    ["off","仅单模型（不启用独立复核）"],
    ...items.filter(m=>m.id!==chat.session.model).map(m=>[m.id,m.label||m.id]),
  ];
}

function PermissionMenu({control}){
  const data=control.session?.toolPermissions;
  const value=data?resolveEffectivePreset(data):control.preset||"auto_edit";
  const choices=PERMISSION_MENU_CHOICES.filter(([id])=>data||id!=="inherit");
  if(value==="custom")choices.push(["custom","自定义细粒度策略"]);
  return h(R.Fragment,null,
    h(Submenu,{label:"执行权限",value,choices,change:preset=>{if(preset!=="custom")control.onSelectPreset?.(preset);}}),
    data&&control.onOpenDetails&&h(Item,{onClick:control.onOpenDetails},"细粒度工具权限与护栏…"));
}

function ConnectorMenu({chat,mode}){
  const project=mode==="research"&&chat.scope?.project;
  const {data}=useRead(chat.request,"connectors",project?{project}:null);
  if(!data?.canProbe||!Array.isArray(data.items))return null;
  const rows=data.items.filter(item=>item?.version&&item.name&&["http","sse","stdio"].includes(item.config?.type));
  if(!rows.length)return null;
  return h(Submenu,{label:"本次科研连接器",value:chat.researchConnector?.version||"",
    choices:[["","不使用"],...rows.map(r=>[r.version,r.name])],
    change:version=>{
      const row=rows.find(r=>r.version===version);
      chat.researchConnector=row?{name:row.name,version:row.version}:null;
      chat.notify();
    }});
}

function sessionTrigger(chat,mode,effort,reviewer,model){
  const badge={plan:"先审方案",delegate:"主从协同"}[mode];
  const paired=!["off","auto","inherit"].includes(reviewer);
  const window=formatWindowBadge(model?.window||model?.contextWindow);
  return originalTrigger(chat.session.model,chat.session.label,mode,effort,chat.disabled,window,badge||(paired?"双模复核":""));
}

export function SessionMenu(props){
  const {scope}=props.chat;
  return h(SessionOptions,{...props,key:JSON.stringify([scope?.project,scope?.chat])});
}

function SessionOptions({chat,onInstructions,onCompact,permissionControl}){
  const options={mode:"research",effort:"default",...chat.session.options};
  const mode=displayMode(chat,options.mode), reviewer=chat.reviewerMode||"inherit";
  const items=chat.catalog?.items||[], id=chat.session.model;
  const [craft,saveCraft]=useCraft();
  const change=useConfigure(chat,options);
  const info=catalogModel(chat.catalog,id);
  const legacy=info&&!Object.hasOwn(info,"effortLevels")&&!Object.hasOwn(info,"supportsEffort");
  const effort=effortForModel(legacy?{...info,supportsEffort:true}:info,options.effort);
  const efforts=effortChoices(effort.levels);
  return h(Menu,{onOpenChange:open=>{if(open)chat.models();}},
    sessionTrigger(chat,mode,effort.value,reviewer,info),
    h(Content,{align:"start",side:"top",className:"w-auto min-w-56"},
      h(Submenu,{label:"模式",value:mode,choices:SESSION_MODES,change:id=>change("mode",id)}),
      h(Submenu,{label:"评审配对",value:reviewer,choices:reviewerChoices(chat,items),change:id=>{
        applySetting(chat,"reviewerMode",id==="inherit"?null:id);
        chat.notify?.();
      }}),
      h(Submenu,{label:"推理强度",value:effort.value,choices:efforts,change:id=>change("effort",id)}),
      effort.reason&&h("p",{className:"max-w-64 px-2 text-xs text-muted-foreground"},effort.reason),
      permissionControl&&h(PermissionMenu,{control:permissionControl}),
      h(Submenu,{label:"阅读字体",value:craft.font,choices:PROSE_FONTS.map(([id,label])=>[id,label]),change:font=>saveCraft({font})}),
      h(Submenu,{label:"回复风格",value:craft.style,choices:[["","默认均衡"],...RESPONSE_STYLES.map(([id,label])=>[id,label])],change:style=>saveCraft({style})}),
      h(ConnectorMenu,{chat,mode:options.mode}),
      onInstructions&&h(Item,{onClick:onInstructions},"会话指令"),
      h("div",{"data-session-context-summary":"true",className:"border-t px-2.5 py-1.5 text-[11px] font-mono text-muted-foreground tabular-nums"},windowDescription(items,id,chat.session.telemetry)),
      (chat.session?.messages?.length>0)&&h("div",{className:"max-w-64 px-2.5 pb-1.5 text-[11px] leading-snug text-muted-foreground"},"KV Cache 缓存前缀提示：长对话中途换模会重算历史前缀；局部疑问建议用 /btw，跨阶段换模建议用 /handoff 净窗接力。"),
      onCompact&&h(Item,{disabled:chat.disabled,onClick:onCompact},"压缩上下文 (/compact)")));
}
