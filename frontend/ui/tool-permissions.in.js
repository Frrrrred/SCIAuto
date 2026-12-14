import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as O} from "./sciauto-button-primitive.js";
import {t as N} from "./HugeiconsIcon-DCG0XTol.js";
import {t as s} from "./CheckListIcon-BvuMuQeM.js";
import {t as z} from "./Loading03Icon-BcN5iSGp.js";
import {readToolEvents} from "./sciauto-chat-state.js";
import * as iconsMod from "./sciauto-icons.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const React=react(),$=jsx(),h=React.createElement;
const ShieldCheckIcon=iconsMod.ShieldCheckSvg||(()=>null);
const modes=[["project","沿用工程授权"],["ask","每次询问"],["allow","允许"],["deny","拒绝"]];
const PRESET_TIER_LABELS=[
  ["ask","谨慎询问 (Ask)"],
  ["auto_edit","受控自动编辑 (Auto-Edit)"],
  ["sandbox_auto","沙箱全自动 (Sandbox-Auto)"],
];
const READONLY_TOOL_SET=new Set([
  "inspect","literature","verify","sciauto_project_info","sciauto_read_attachment",
  "sciauto_list_files","sciauto_read_file","sciauto_search_workspace","sciauto_literature_search",
  "sciauto_literature_read","sciauto_inspect_table_precision","sciauto_memory_recall",
  "sciauto_activate_toolpack","sciauto_ask_question",
]);
const WORKSPACE_EDIT_SET=new Set([
  "table","chart","report","sciauto_write_file","sciauto_edit_file",
  "sciauto_csv_summary","sciauto_column_notebook","sciauto_handoff_pack","sciauto_memory_propose",
]);

function isReadonlyToolName(name){
  return READONLY_TOOL_SET.has(name)||name.startsWith("sciauto_read_")||name.startsWith("sciauto_list_")||name.startsWith("sciauto_inspect_")||name.startsWith("sciauto_literature_");
}

function expectedPresetMode(preset,name){
  if(isReadonlyToolName(name))return "allow";
  if(preset==="ask")return "ask";
  if(preset==="auto_edit")return WORKSPACE_EDIT_SET.has(name)?"allow":"ask";
  return "allow";
}

export function resolveEffectivePreset(data){
  if(typeof data?.sandboxOnly==="boolean")return data.preset;
  const tools=Object.keys(data?.tools||{});
  const policies=data?.policies||{};
  if(tools.length>0){
    const allProject=tools.every(t=>((policies[t]?.mode||"project")==="project"));
    if(allProject)return "inherit";
    for(const [presetId] of PRESET_TIER_LABELS.filter(([id])=>id!=="sandbox_auto")){
      if(tools.every(t=>(policies[t]?.mode||"project")===expectedPresetMode(presetId,t)))return presetId;
    }
    return "custom";
  }
  if(data?.preset==="sandbox_auto")return "custom";
  if(["inherit","ask","auto_edit","custom"].includes(data?.preset))return data.preset;
  return "inherit";
}

function PresetTierBar({currentPreset,disabled,onSelectPreset}){
  return h("div",{"aria-label":"三档工具权限快捷预设","data-permission-effective":currentPreset,className:"flex flex-wrap items-center gap-1 rounded-xl border bg-background/60 p-1 text-[11px]"},
    PRESET_TIER_LABELS.map(([id,label])=>h("button",{
      key:id,
      type:"button",
      disabled,
      "data-permission-preset":id,
      "aria-pressed":currentPreset===id,
      onClick:()=>onSelectPreset?.(id),
      className:currentPreset===id
        ? "flex-1 rounded-lg bg-teal-500/15 px-2 py-1 font-medium text-teal-700 dark:text-teal-300"
        : "flex-1 rounded-lg px-2 py-1 text-muted-foreground hover:bg-muted hover:text-foreground",
    },label)));
}

function RequestCard({row,count:t,label:c,choose,busy}){
  const e={toolName:c,title:"请求使用 "+c},d=row.agentLabel,u=row.input,i=choose,a=Boolean(busy),o=busy;
  /* ORIGINAL_PERMISSION_CARD */
}

function OwnershipAndHookBanner(){
  return h("div",{"aria-label":"四级归属与护栏状态",className:"flex flex-wrap items-center gap-1.5 rounded-xl border bg-muted/35 px-2.5 py-1.5 text-[11px] text-muted-foreground"},
    h(ShieldCheckIcon,{className:"size-3.5 shrink-0 text-teal-400"}),
    h("span",{className:"font-medium text-foreground"},"归属与护栏"),
    h("span",null,"raw/ 只读保护"),
    h("span",null,"· 新建文件免批"),
    h("span",null,"· 跨代理消息降格"));
}

function ToolPolicyRows({data,change,disabled}){
  return h("div",{className:"grid max-h-48 gap-1.5 overflow-y-auto pr-0.5"},
    Object.entries(data.tools||{}).map(([tool,label])=>{
      const rule=data.policies?.[tool]||{mode:"project",revision:0};
      return h("label",{key:tool,className:"flex items-center justify-between gap-2 rounded-lg border bg-background/60 px-2.5 py-1 text-xs"},
        h("span",{className:"truncate text-foreground/90"},label),
        h(StudioSelect,{"aria-label":label+"权限",value:rule.mode,disabled,onChange:e=>change(tool,e.target.value,rule.revision)},
          modes.map(([id,title])=>h("option",{key:id,value:id},title))));
    }));
}

function Rules({data,change,disabled}){
  return h("details",{className:"mb-1 text-xs text-muted-foreground"},h("summary",{className:"cursor-pointer"},"会话工具权限与护栏设置"),
    h("div",{className:"mt-1.5 space-y-2"},
      h(OwnershipAndHookBanner,null),
      h(ToolPolicyRows,{data,change,disabled})));
}

const decisions={done:"已完成",denied:"已拒绝",revoked:"已撤回",expired:"已超时",stopped:"本轮已停止"};
const kinds={request:"请求",result:"结果",error:"错误",unknown:"结果未确认"};

function EventList({session,request}){
  const {project,id:chat,toolEventStream:{head}}=session;
  const cursor=React.useRef(0);
  const [rows,append]=React.useReducer((old,more)=>old.concat(more),[]);
  const [error,fail]=React.useState(""),[attempt,retry]=React.useReducer(n=>n+1,0);
  React.useEffect(()=>{
    let active=true;
    function receive(page){
      cursor.current=page[page.length-1].seq;
      append(page);
    }
    fail("");
    readToolEvents(cursor.current,head,after=>request("tool-events",{project,chat,after}),receive,()=>active)
      .catch(e=>{if(active)fail(e.message);});
    return ()=>{active=false;};
  },[project,chat,head,request,attempt]);
  return h(React.Fragment,null,h("ol",{className:"grid max-h-52 gap-2 overflow-auto p-2"},rows.map(row=>
    h("li",{key:row.seq,"data-tool-event":row.seq,"data-kind":row.kind,"data-call-id":row.callId,"data-job":row.job},
      h("strong",null,"#"+row.seq+" "+kinds[row.kind]+" · "+(session.toolPermissions.tools[row.tool]||row.tool)),
      h("div",{className:"break-all"},"调用 "+row.callId),h("pre",{className:"whitespace-pre-wrap break-words"},row.value)))),
    error&&h("button",{type:"button",onClick:retry},error+" · 重新读取"));
}

function History({session,request,data,role}){
  const closed=(data.calls||[]).filter(row=>decisions[row.status]);
  const stream=session.toolEventStream;
  if(!closed.length&&!stream?.head)return null;
  return h("details",{className:"text-xs text-muted-foreground"},
    h("summary",{className:"cursor-pointer"},"工具执行记录"),
    stream?.head>0&&h(EventList,{key:session.project+session.id+":"+stream.generation,session,request}),
    h("ol",{className:"grid max-h-44 gap-2 overflow-auto p-2"},closed.map(row=>
      h("li",{key:row.id,"data-tool-receipt":row.id},
        h("strong",null,data.tools[row.tool]+" · "+decisions[row.status]),
        h("div",{className:"break-all"},[role,row.model,"任务 "+row.job].filter(Boolean).join(" · "))))));
}

export function PermissionPopoverTrigger({session,request,update,refresh,writable}){
  const [open,setOpen]=React.useState(false);
  const [busy,setBusy]=React.useState(""),[error,setError]=React.useState("");
  const wrapRef=React.useRef?(React.useRef(null)):{current:null};
  const data=session?.toolPermissions;

  if(React.useEffect){
    React.useEffect(()=>{
      if(!open||typeof document==="undefined")return;
      function onDown(ev){if(wrapRef.current&&!wrapRef.current.contains(ev.target))setOpen(false);}
      function onKey(ev){if(ev.key==="Escape")setOpen(false);}
      document.addEventListener("mousedown",onDown);
      document.addEventListener("keydown",onKey);
      return ()=>{document.removeEventListener("mousedown",onDown);document.removeEventListener("keydown",onKey);};
    },[open]);
  }

  if(!writable||!data)return null;
  async function post(route,args,action){
    setBusy(action);setError("");
    const scope={project:session.project,chat:session.id};
    try {
      const receipt=await request(route,route==="lab-resources"?{project:scope.project,...args}:{...scope,...args});
      update?.(scope,receipt);
    } catch(err) {
      if(err.code==="tool_policy_changed"){
        try {await refresh?.();setError("工具策略已由其他窗口更新，请核对当前设置");}
        catch(readError){setError(readError.message);}
      } else setError(err.message);
    }
    finally{setBusy("");}
  }
  const set=(tool,mode,revision)=>post("tool-policy",{tool,mode,revision},mode);
  const applyPreset=preset=>post("lab-resources",{op:"r16-permission-preset",args:{chat:session.id,preset,expected:data.policyVersion}},preset);
  const customCount=Object.values(data.policies||{}).filter(r=>r?.mode&&r.mode!=="project").length;
  const activeCount=(data.calls||[]).filter(r=>r.status==="running"||r.status==="allowed").length;
  const currentPreset=resolveEffectivePreset(data);
  const shortPreset={inherit:"沿用工程",ask:"询问",auto_edit:"自动编辑",sandbox_auto:"全自动",custom:"自定义"}[currentPreset]||"自定义";

  return h("div",{ref:wrapRef,className:"relative inline-flex items-center"},
    h("button",{
      type:"button",
      "data-composer-guardrail-trigger":"true",
      "aria-label":"工具权限与科研护栏",
      "aria-expanded":open,
      "data-sciauto-tip":"三档工具权限预设与科研安全护栏（raw/ 只读 · 新建文件免批 · 跨代理消息降格）",
      onClick:()=>setOpen(v=>!v),
      className:"sciauto-composer-pill inline-flex h-7.5 items-center gap-1.5 rounded-full px-2.5 text-[12.5px] font-medium text-muted-foreground transition-colors hover:bg-muted/70 hover:text-foreground",
    },
      h(ShieldCheckIcon,{className:"size-3.5 shrink-0 text-teal-500 dark:text-teal-400"}),
      h("span",null,currentPreset==="custom"?`${shortPreset}${data.sandboxOnly?" · 沙箱已启用":""} · ${customCount}`:shortPreset),
      activeCount>0&&h("span",{className:"size-1.5 rounded-full bg-teal-400","aria-hidden":"true"})),
    open&&h("div",{
      role:"dialog",
      "aria-label":"工具权限与护栏浮层",
      className:"sciauto-popover-panel absolute bottom-full left-0 z-[75] mb-2 w-[min(23rem,calc(100vw-2rem))] space-y-2.5 rounded-2xl border bg-popover p-3 text-xs text-popover-foreground shadow-xl",
    },
      h("div",{className:"flex items-center justify-between gap-2 border-b pb-2"},
        h("span",{className:"font-medium text-foreground"},"三档工具权限预设与安全护栏 · "+(currentPreset==="custom"?"当前自定义":currentPreset==="inherit"?"沿用工程":"匹配预设")),
        h("button",{type:"button","aria-label":"关闭权限浮层",onClick:()=>setOpen(false),className:"inline-flex size-6 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground"},"×")),
      h(PresetTierBar,{currentPreset,disabled:!!busy,onSelectPreset:applyPreset}),
      h(OwnershipAndHookBanner,null),
      h(ToolPolicyRows,{data,change:set,disabled:!!busy}),
      h(History,{data,role:session.assignment?.name||"主会话",session,request}),
      error&&h("p",{role:"alert"},error)));
}

export function ToolPermissions({session,request,update,writable,inlineOnly=false}){
  const [busy,setBusy]=React.useState(""),[error,setError]=React.useState("");
  const data=session.toolPermissions;
  if(!writable||!data)return null;
  async function post(route,args,action){
    setBusy(action);setError("");
    try{const scope={project:session.project,chat:session.id};await request(route,route==="lab-resources"?{project:scope.project,...args}:{...scope,...args});
      update(await request("conversation",scope));}catch(err){setError(err.message);}
    finally{setBusy("");}
  }
  const set=(tool,mode,revision)=>post("tool-policy",{tool,mode,revision},mode);
  const answer=(row,decision)=>post("answer-tool",{requestId:row.id,decision,revision:row.revision},decision);
  const pending=data.calls.filter(r=>r.status==="pending").reverse();
  const active=data.calls.filter(r=>r.status==="running"||r.status==="allowed");
  if(inlineOnly&&!pending.length&&!active.length&&!error)return null;
  return h("section",{"aria-label":"工具授权",className:pending.length||active.length||error?"mb-2 space-y-1.5":"mb-0"},
    !inlineOnly&&h("div",{"data-composer-relocated":"true"},h(Rules,{data,change:set,disabled:!!busy})),
    pending.length>0 && h("div",{"data-permission-request":pending[0].id},
      h(RequestCard,{row:pending[0],count:pending.length,label:data.tools[pending[0].tool],busy,choose:d=>answer(pending[0],d)})),
    active.map(row=>h("div",{key:row.id,"data-authorized-tool":row.id,className:"flex items-center justify-between gap-2 rounded-xl border bg-card/60 px-3 py-1.5 text-xs"},
      h("span",null,data.tools[row.tool]+" · 已授权执行"),h(O,{size:"sm",variant:"outline",disabled:!!busy,onClick:()=>answer(row,"revoke")},"撤回本次授权"))),
    !inlineOnly&&h("div",{"data-composer-relocated":"true"},h(History,{data,role:session.assignment?.name||"主会话",session,request})),
    error&&h("p",{role:"alert"},error));
}
