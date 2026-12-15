import {HomeMenus} from "./sciauto-home-menus.js";
import {t as ModelIcon} from "./sciauto-model-icon.js";
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as Icon} from "./HugeiconsIcon-DCG0XTol.js";
import {t as Arrow} from "./ArrowUp02Icon-DdXzxfyQ.js";
import {t as Plus} from "./PlusSignIcon-CwG3nxfu.js";
import {t as Menu,h as Trigger,r as MenuBody,a as Item,c as RadioGroup,l as RadioItem} from "./dropdown-menu-Dargi7P8.js";
import {Editor,Suggestions,commands,taskIcon} from "./sciauto-editor.js";
import {ContextStrip} from "./sciauto-editor-context.js";
import {MemberPicker} from "./sciauto-member-picker.js";
import * as sessionMenuMod from "./sciauto-session-menu.js";
import * as proseCraftMod from "./sciauto-prose-craft.js";
import * as modelPickerMod from "./sciauto-model-picker.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement, noCatalog={items:[]};
const SessionMenu=sessionMenuMod.SessionMenu,clusterPrompt=sessionMenuMod.clusterPrompt||(x=>x);
const readActiveResponseStyle=proseCraftMod.readActiveResponseStyle||(()=>"");
const StudioModelPicker=modelPickerMod.StudioModelPicker||(()=>null),reconcileEffortForModel=modelPickerMod.reconcileEffortForModel||((m,o)=>o||defaultOptionsFor(m));
const commandLabels={
  plan:"只读规划模式 (/plan)",
  goal:"并行 DAG 科研目标 (/goal)",
  btw:"旁路临时快问 (/btw)",
  compact:"压缩上下文 (/compact)",
  handoff:"生成 Process.md 并净窗续跑 (/handoff)",
  doctor:"环境与后台进程体检 (/doctor)",
  terminal:"开关底部多标签终端 (/terminal)",
  permissions:"切换三档工具权限 (/permissions)",
  "vibe-init":"一键初始化 Vibe Research 工程骨架 (/vibe-init)",
  rebuttal:"审稿意见逐点回复函 (/rebuttal)",
  humanize:"中英结构级自然化学术润色 (/humanize)",
  clear:"开启全新干净会话 (/clear)",
};
const id=()=>crypto.randomUUID().replaceAll("-","");
const MAX_ATTACHMENT_BYTES = 16 * 1024 * 1024;

let _ensuringProjectPromise = null;
export function ensureDefaultProjectOnce(request){
  if(typeof request!=="function")return Promise.resolve(null);
  if(!_ensuringProjectPromise){
    _ensuringProjectPromise=Promise.resolve()
      .then(()=>request("ensure-project",{}))
      .finally(()=>{_ensuringProjectPromise=null;});
  }
  return _ensuringProjectPromise;
}

function bytesToBase64(bytes){
  const chunks=[];
  for(let i=0;i<bytes.length;i+=0x8000){
    chunks.push(String.fromCharCode(...bytes.subarray(i,i+0x8000)));
  }
  const binary=chunks.join("");
  if(typeof btoa==="function")return btoa(binary);
  return Buffer.from(bytes).toString("base64");
}

function formatBytes(size){
  const n=Number(size)||0;
  if(n<1024)return n+" B";
  if(n<1024*1024)return (n/1024).toFixed(1)+" KB";
  return (n/(1024*1024)).toFixed(2)+" MB";
}

function inferBadge(file){
  if(file.kind)return String(file.kind).toUpperCase().slice(0,6);
  const ext=(String(file.name||"").split(".").pop()||"").toUpperCase();
  return ext&&ext.length<=5?ext:"FILE";
}

function skillGroup(skills,scope,text){
  const visible=skills.filter(s=>(s.scope||"project")===scope&&(s.slug+" "+s.label).toLowerCase().includes(text));
  return {header:scope==="host"?"主机技能":"工程技能",items:visible.map(skillSuggestion)};
}
function skillSuggestion(s){
  return {...s,id:s.slug,kind:"skill",icon:taskIcon,primary:"/"+s.slug,secondary:s.version?s.label+" · "+s.version:s.label};
}
function sections(trigger,tasks,skills,fuzzyMentions=[]){
  const text=trigger.query.toLowerCase();
  if(trigger.char==="/")return [{header:"命令（12 项统一操控）",status:"没有匹配的命令",items:commands
    .filter(c=>c.slug.includes(text)||(commandLabels[c.slug]||"").toLowerCase().includes(text)).map(c=>({...c,id:c.slug,kind:"command",primary:"/"+c.slug,description:commandLabels[c.slug]}))},
    ...["project","host"].map(scope=>skillGroup(skills,scope,text)).filter(section=>section.items.length)];
  const mentionGroup=fuzzyMentions.length?[{
    header:"精准引用（@file / @folder / @skill / @agent / @memory / @turn）",
    status:"没有匹配的工程引用",
    items:fuzzyMentions.slice(0,12).map(m=>({
      id:`${m.kind}:${m.value}`,
      kind:"fuzzy-mention",
      mentionToken:"@"+m.kind+":"+encodeURIComponent(m.value)+(m.kind==="memory" && m.version ? "#"+encodeURIComponent(m.version) : ""),
      label:m.label,
      primary:m.label,
      secondary:m.detail||m.kind,
      icon:taskIcon,
    })),
  }]:[];
  return [
    ...mentionGroup,
    {header:"任务",status:"没有匹配的任务",items:tasks.filter(t=>t.title.toLowerCase().includes(text)).slice(0,6)
      .map(t=>({id:t.id,kind:"conversation",label:t.title,primary:t.title,icon:taskIcon}))},
  ];
}

function AddMenu({locked,upload,member,menus,dataFigure,research,notebook,editFile}){
  const action=(name,callback)=>h(Item,{key:name,onClick:callback,className:"h-7.5 gap-1.5 text-sm font-medium"},name);
  return h(Menu,null,h(Trigger,{render:h(Button,{type:"button",disabled:locked,variant:"ghost",size:"icon",
    className:"size-7 text-muted-foreground transition-none hover:bg-highlight!", "aria-label":"添加","data-sciauto-tip":"添加附件或工程资料"},
    h(Icon,{icon:Plus,strokeWidth:2}))}),h(MenuBody,{side:"top",align:"start",className:"w-auto"},
      action("上传科研附件（PDF/图/数据 ≤16MB）",upload),
      action("添加工程文件",member),
      editFile&&action("编辑工程文件",editFile),
      notebook&&action("打开数据与 Notebook 分栏",notebook),
      dataFigure&&action("选择工程数据绘图",dataFigure),
      research&&action("打开文稿与文献分栏",research),
      menus
));
}

export async function uploadValues(files, context = null){
  if(files.length>12)throw Error("每次最多选择 12 个附件");
  if(!context?.request){
    if(files.reduce((s,f)=>s+f.size,0)>65536)throw Error("附件合计超过 64 KiB 或 12 个文件");
    const utf8=new TextDecoder("utf-8",{fatal:true});
    return Promise.all(files.map(async file=>{
      const text=utf8.decode(await file.arrayBuffer());
      if(text.includes("\0"))throw Error("此模型连接接受 UTF-8 文本附件");
      return {name:file.name,text};
    }));
  }
  for(const file of files){
    if((file.size||0)>MAX_ATTACHMENT_BYTES){
      throw Error(`单个附件不能超过 16 MiB：${file.name}`);
    }
  }
  let projectId=context.project||"";
  if(!projectId){
    const ensured=await ensureDefaultProjectOnce(context.request);
    projectId=ensured?.id||"";
    if(projectId)context.onProjectEnsured?.(ensured);
  }
  const staged=[];
  for(const file of files){
    const bytes=new Uint8Array(await file.arrayBuffer());
    const response=await context.request("stage-attachment",{
      project:projectId,
      name:file.name,
      encoded:bytesToBase64(bytes),
    });
    const att=response.attachment||response;
    staged.push({
      name:att.name||file.name,
      text:att.text||`[已上传附件 ${file.name}]`,
      stagedPath:att.stagedPath||att.path,
      path:att.stagedPath||att.path,
      size:att.size??bytes.byteLength,
      kind:att.kind,
      sha256:att.sha256,
      stagedReceipt:att.stagedReceipt,
    });
  }
  return staged;
}

function saved(key){
  try{return JSON.parse(sessionStorage.getItem(key)) || {};}catch{return {};}
}

export function draftTarget(scope){
  return saved("sciauto.home."+scope).target ?? scope;
}

function defaultOptionsFor(modelObj){
  const effort=modelObj?.supportsEffort!==false?"high":"default";
  return {...(modelObj?.defaults||{}),mode:"research",effort};
}

function useSetup(scope,defaultKey){
  const key="sciauto.home."+scope;
  const [setup,change]=R.useState(()=>({target:defaultKey,model:"",folder:null,files:[],...saved(key)}));
  const latest=R.useRef(setup);
  R.useEffect(()=>{
    function cleared(event){
      if(event.detail!==scope)return;
      latest.current={target:defaultKey,model:"",folder:null,files:[]};
      change(latest.current);
    }
    window.addEventListener("sciauto-home-cleared",cleared);
    return ()=>window.removeEventListener("sciauto-home-cleared",cleared);
  },[scope,defaultKey]);
  function update(values){
    // Reserve the same setup the request uses, even when React batches the render.
    const old=latest.current;
    latest.current={...old,...(typeof values==="function"?values(old):values)};
    try{sessionStorage.setItem(key,JSON.stringify(latest.current));}catch{}
    change(latest.current);
  }
  return [setup,update,()=>sessionStorage.removeItem(key)];
}

function useCatalogue(request,project){
  const [catalog,setCatalog]=R.useState(noCatalog),serial=R.useRef(0);
  const reload=R.useCallback(async()=>{
    const sequence=++serial.current;
    try{const value=await request("draft-models",{project:project||null});if(sequence===serial.current)setCatalog({...value,project});return value;}
    catch(e){if(sequence===serial.current)setCatalog({...noCatalog,error:e.message});}
  },[request,project]);
  R.useEffect(()=>{
    reload();
    if(typeof window!=="undefined")window.addEventListener("sciauto-models-changed",reload);
    return ()=>{
      serial.current++;
      if(typeof window!=="undefined")window.removeEventListener("sciauto-models-changed",reload);
    };
  },[reload]);
  return [catalog,reload];
}

function HomeControls({locked,available,catalog,setup,update,reload,upload,member,pickMenu,skills,tasks,host,request}){
  const choice=catalog.items.find(item=>item.id===setup.model);
  const reviewerMode=setup.reviewerMode||"auto";
  const menu={
    scope:{project:setup.target||""},
    request:request||(()=>Promise.resolve({items:[]})),
    researchConnector:setup.researchConnector||null,
    clusterMode:Boolean(setup.clusterMode),
    setClusterMode:flag=>update({clusterMode:Boolean(flag)}),
    delegateMode:Boolean(setup.delegateMode),
    setDelegateMode:flag=>update({delegateMode:Boolean(flag)}),
    reviewerMode,
    setReviewerMode:mode=>update({reviewerMode:mode||"auto"}),
    session:{model:setup.model,label:choice?.label,routingStage:setup.stage||(setup.model?"locked":"balanced"),options:setup.options||defaultOptionsFor(choice)},
    catalog,
    disabled:locked,
    models:reload,
    choose:id=>{
      const nextModel=catalog.items.find(row=>row.id===id);
      update({model:id,stage:"locked",options:reconcileEffortForModel(nextModel,setup.options||defaultOptionsFor(nextModel))});
    },
    chooseStage:stage=>{
      const id=catalog.recommendations?.[stage]?.model;
      const nextModel=catalog.items.find(row=>row.id===id);
      if(nextModel)update({stage,model:id,options:defaultOptionsFor(nextModel)});
    },
    configure:options=>update({options}),
    notify:()=>{if(menu.researchConnector!==setup.researchConnector)update({researchConnector:menu.researchConnector});},
  };
  const homePermControl={
    preset:setup.permPreset||"auto_edit",
    onSelectPreset:preset=>update({permPreset:preset}),
  };
  return h("div",{className:"flex flex-nowrap items-center justify-between gap-3 px-2.5 pb-1"},
    h("div",{className:"flex min-w-0 flex-1 flex-nowrap items-center gap-1.5 overflow-x-auto no-scrollbar"},
      h(HomeMenus,{tasks,skills,host,pick:pickMenu},menus=>h(AddMenu,{locked,upload,member,menus})),
      h(StudioModelPicker,{
        items:catalog.items,
        capabilities:catalog.capabilities,
        recommendations:catalog.recommendations,
        activeModelId:setup.model||"",
        activeLabel:choice?.label||"",
        routingStage:menu.session.routingStage,
        writable:!locked,
        disabled:locked,
        projectId:setup.target||"",
        request,
        onChooseModel:id=>menu.choose(id),
        onChooseStage:st=>st==="locked"?(setup.model&&menu.choose(setup.model)):menu.chooseStage(st),
        onReloadModels:reload,
      }),
      h(SessionMenu,{chat:menu,permissionControl:homePermControl})),
    h("div",{className:"flex shrink-0 flex-nowrap items-center gap-1.5"},
      h("button",{
        type:"button",
        "data-composer-sidechat-trigger":"true",
        "data-sciauto-tip":"打开旁路快问抽屉 (/btw)",
        onClick:()=>{if(typeof window!=="undefined")window.dispatchEvent(new CustomEvent("sciauto-open-side-chat",{detail:{project:setup.target||"",model:setup.model||""}}));},
        className:"sciauto-composer-pill inline-flex h-7 shrink-0 items-center rounded-full px-2.5 text-xs text-muted-foreground hover:bg-muted/70 hover:text-foreground",
      },"/btw"),
      h(Button,{type:"submit",size:"icon",className:"size-7 shrink-0 transition-none",
        disabled:!available,"aria-label":"发送","data-sciauto-tip":"发送"},h(Icon,{icon:Arrow,strokeWidth:2,className:"size-4"}))));
}

function useOperation(){
  const [pending,setPending]=R.useState(""),[error,fail]=R.useState(""),[notice,inform]=R.useState("");
  const active=R.useRef(null);
  R.useEffect(()=>()=>{active.current=null;},[]);
  function cancel(){active.current=null;setPending("");}
  async function run(kind,work){
    if(active.current)return;
    const ticket=Symbol(kind),current=()=>active.current===ticket;
    active.current=ticket;setPending(kind);fail("");inform("");
    try{await work(current);}
    catch(e){if(current())fail(e.message);}
    finally{if(current())cancel();}
  }
  return {pending,error,fail,notice,inform,run,cancel};
}

export function useSkills(request,key,fail){
  const [skills,setSkills]=R.useState([]);
  R.useEffect(()=>{
    let live=true;setSkills([]);
    let serial=0;
    function reload(){const ticket=++serial;request("draft-skills",{project:key}).then(result=>{if(live&&ticket===serial)setSkills(result.items);})
      .catch(e=>{if(live&&ticket===serial){setSkills([]);fail(e.message);}});}
    reload();window.addEventListener("focus",reload);window.addEventListener("sciauto-skills-changed",reload);
    return ()=>{live=false;window.removeEventListener("focus",reload);window.removeEventListener("sciauto-skills-changed",reload);};
  },[key,request]);
  return skills;
}

function selection(setup,key,row,mode){
  const prior=key===setup.target?setup:{folder:null,files:[],skills:{}};
  if(mode==="folder")return {...prior,target:key,folder:row};
  const files=prior.files.filter(f=>f.path!==row.path);
  return {...prior,target:key,files:[...files,row]};
}

function useMembers(setup,update,operation,signal,request){
  const [picker,show]=R.useState("");
  R.useEffect(()=>{if(signal)show("folder");},[signal]);
  function select(key){operation.cancel();update({target:key,folder:null,files:[],skills:{}});}
  function picked(key,row){
    operation.cancel();update(selection(setup,key,row,picker));show("");
  }
  function upload(files){
    return operation.run("正在解析科研附件…",async current=>{
      const values=await uploadValues(files,{
        request,
        project:setup.target,
        onProjectEnsured:ensured=>{if(ensured?.id)update({target:ensured.id});},
      });
      if(values.length+setup.files.length>12)throw Error("最多选择 12 个附件");
      if(current())update(old=>({files:[...old.files,...values]}));
    });
  }
  return {picker,show,select,picked,upload};
}

export function selectedSkills(skills,draft){
  return Object.entries(skills || {}).filter(([slug])=>draft.includes("@[skill:"+slug+"|"))
    .map(([skill,stamp])=>({skill,stamp}));
}

export function bodyFor(setup,draft){
  const trimmed=draft.trim();
  const isPlanCmd=/^\/plan(?:\s+([\s\S]*))?$/i.exec(trimmed);
  const academic=/^\/(rebuttal|humanize)(?:\s+([\s\S]*))?$/i.exec(trimmed);
  const academicText=academic&&[academic[1].toLowerCase()==="rebuttal"?"请基于当前工程证据构建逐点审稿回复函（Point-by-Point Rebuttal）。":"请对所选文稿执行结构级自然化学术润色并严格锁定全部统计数值与引文键。",academic[2]?.trim()].filter(Boolean).join("\n\n");
  const rawText=academic?academicText:isPlanCmd?(isPlanCmd[1]?.trim()||"请对当前科研工程执行只读勘察并给出分步研究与实现计划。"):(trimmed?draft:(setup.files.length?"请阅读并分析所附科研文件，给出关键结论与下一步建议。":""));
  const refs=selectedSkills(setup.skills,rawText);
  const cleanFiles=setup.files.map(f=>f.ticket?f:(f.stagedPath?{name:f.name,stagedPath:f.stagedPath,stagedReceipt:f.stagedReceipt,size:f.size,sha256:f.sha256,kind:f.kind,text:f.text}:{name:f.name,text:f.text}));
  const connectorRef=setup.researchConnector&&(!isPlanCmd)?[{researchConnector:setup.researchConnector}]:[];
  const extraGoalFlag=/^\/goal(?:\s|$)/i.test(trimmed)&&!/^\/goal\s+联合科研/i.test(trimmed)?[{agentWorkflow:true}]:[];
  return {
    ...(setup.reviewerMode&&setup.reviewerMode!=="auto"?{reviewer:setup.reviewerMode==="off"?{mode:"off"}:{mode:"model",model:setup.reviewerMode}}:{}),
    ...(isPlanCmd?{forcePlanMode:true}:{}),
    project:setup.target,
    model:setup.model,
    prompt:clusterPrompt(rawText,setup.clusterMode && !trimmed.startsWith("/")),
    folder:setup.folder,
    files:[...cleanFiles,...refs,...connectorRef,...extraGoalFlag],
  };
}

const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));

function sameDraft(key,entry,scope){
  return saved(key).id===entry.id && (sessionStorage.getItem("sciauto.draft."+scope)||"")===entry.text
    && sessionStorage.getItem("sciauto.home."+scope)===entry.setup;
}
function hasPendingDraft(scope){
  const key="sciauto.intent."+scope,entry=saved(key);
  return Boolean(entry.id)&&sameDraft(key,entry,scope);
}
function requireReceipt(ok){
  if(!ok)throw Error("未取得有效回执，已保留草稿。");
}
function hasId(value){
  return typeof value==="string"&&value.trim()!=="";
}
function chatId(receipt,project){
  requireReceipt(hasId(receipt?.id)&&receipt.project===project);
  return receipt.id;
}
function stopped(status){
  return status==="failed"||status==="stopped";
}
function completed(status){
  return status==="done"||status==="complete";
}
function homeReceipt(result,project,intent){
  chatId(result,project);
  requireReceipt(!Object.hasOwn(result,"intent")||result.intent===intent);
  requireReceipt(stopped(result.status)||completed(result.status)||
    ["queued","armed","sent","running","paused","blocked","ready","resume"].includes(result.status));
  return result;
}
function unreserved(result){
  return result!=null&&typeof result==="object"&&!Array.isArray(result)&&!Object.keys(result).length;
}
function settle(scope,entry,result,props){
  const key="sciauto.intent."+scope;
  if(completed(result.status)&&sameDraft(key,entry,scope)){
    sessionStorage.removeItem("sciauto.home."+scope);props.onDraft("");
    window.dispatchEvent(new CustomEvent("sciauto-home-cleared",{detail:scope}));
  }
  if(saved(key).id===entry.id&&(completed(result.status)||stopped(result.status)))sessionStorage.removeItem(key);
}

async function followStart(request,body,entry,current,open){
  const args={project:body.project,intent:entry.id};
  let finished=false,opened=false;
  const completion=request("start-home-turn",{...body,intent:entry.id}).finally(()=>{finished=true;});
  // One observer for the whole turn. Late reads lose ownership as soon as the write settles.
  const active=()=>!finished&&current();
  async function discover(){
    while(active()){
      await delay(180);
      if(!active())return;
      let found;
      try{
        found=await request("home-status",args);
        if(unreserved(found))continue;
        homeReceipt(found,args.project,args.intent);
      }catch{return;}
      if(active()&&!stopped(found.status)){opened=true;open(found);}
      return;
    }
  }
  await Promise.race([completion,discover()]);
  const result=homeReceipt(await completion,args.project,args.intent);
  if(!opened&&current()&&!stopped(result.status))open(result);
  return result;
}

async function initializeVibe({setup,operation},props,project,topic,current){
  const files=setup.files||[];
  if(files.length>1)throw Error("每次初始化可以选择一个 TeX、Bib 或论文源码包");
  const args={action:"vibe-scaffold",topic,sourceAttachment:files[0]};
  const result=await props.request("lab-resources",{project,op:"r16-handoff",args});
  if(!current())return;
  requireReceipt(result?.ok===true);
  if(result.recoveryPaths?.length)operation.inform("交接文件的恢复位置："+result.recoveryPaths.join("、"));
  props.onDraft("");
}

async function applyPreset(request,project,chat,preset,current){
  const info=await request("conversation",{project,chat});
  if(!current())return;
  const expected=info?.toolPermissions?.policyVersion;
  requireReceipt(chatId(info,project)===chat&&hasId(expected));
  const result=await request("lab-resources",{project,op:"r16-permission-preset",args:{chat,preset,expected}});
  if(current())requireReceipt(hasId(result?.policyVersion));
}

async function runCommand(cmd,arg,project,state,props,current){
  const {request}=props;
  let chat=state.commandChat;
  if(cmd==="vibe-init")return initializeVibe(state,props,project,arg,current);
  if(cmd==="clear"||cmd==="terminal"&&!chat){
    const made=await request("new-chat",{project});
    if(!current())return;
    chat=chatId(made,project);
  }else if(!chat)throw Error("请选择要操作的已有会话。");
  if(cmd==="compact"){
    const result=await request("compact-chat",{project,chat});
    if(!current())return;
    requireReceipt(Number.isFinite(result?.afterBytes)&&result.afterBytes<result.beforeBytes);
  }
  if(cmd==="permissions")await applyPreset(request,project,chat,arg,current);
  if(cmd==="handoff"){
    const made=await request("lab-resources",{project,op:"r16-handoff",args:{action:"clean-window",chat,note:arg}});
    if(!current())return;
    requireReceipt(made?.sourceChat===chat&&chatId(made,project)!==chat);
    chat=made.id;
    if(made.bootstrapPrompt)sessionStorage.setItem("sciauto.draft."+chat,made.bootstrapPrompt);
  }
  if(!current())return;
  props.onDraft("");props.openChat({id:chat,project});
  if(cmd==="terminal")window.dispatchEvent(new CustomEvent("sciauto-toggle-terminal",{detail:{project,chat,open:true}}));
}

function turnBody({setup,catalog},draft,target){
  const choice=catalog.items.find(row=>row.id===setup.model);
  const stage=setup.stage||(setup.model?"locked":"balanced");
  const {forcePlanMode,...raw}=bodyFor({...setup,target},draft);
  const options={...(setup.options||defaultOptionsFor(choice))};
  if(forcePlanMode)options.mode="plan";
  const style=readActiveResponseStyle();
  if(style)options.responseStyle=style;
  return {stage,...raw,options};
}

function retryBody(prior,body,draft,key,scope){
  if(!/^[0-9a-f]{32}$/.test(prior.id)||prior.text!==draft||prior.project!==body.project)return;
  if(prior.body===JSON.stringify(body))return body;
  // A refreshed catalogue can change implicit defaults, never an explicit selection.
  if(!prior.uncertain||!sameDraft(key,prior,scope))return;
  try{
    const old=JSON.parse(prior.body);
    if(old.options.responseStyle!==body.options.responseStyle)return;
    if(JSON.stringify({...body,options:old.options})===prior.body)return old;
  }catch{}
}

function rememberError(key,entry,error){
  const stored=saved(key);
  if(stored.id!==entry.id)return;
  if(error.code==="route_changed")sessionStorage.removeItem(key);
  else if(!error.status||error.status>=500||error.status<300)sessionStorage.setItem(key,JSON.stringify({...stored,uncertain:true}));
}

async function startDraft(state,props,current,project){
  const {scope,catalog}=state,key="sciauto.intent."+scope;
  const prior=saved(key);
  const fresh=turnBody(state,props.draft,project);
  const previous=retryBody(prior,fresh,props.draft,key,scope);
  const entry={body:JSON.stringify(previous||fresh),id:previous?prior.id:id(),project,text:props.draft,
    version:previous&&prior.uncertain?prior.version:catalog.version,setup:sessionStorage.getItem("sciauto.home."+scope)};
  const owns=()=>current()&&sameDraft(key,entry,scope);
  const open=result=>{
    sessionStorage.setItem(key,JSON.stringify({...entry,opened:true}));
    props.openChat(result);
  };
  let result;
  if(previous){
    const found=await props.request("home-status",{project,intent:prior.id});
    if(!owns())return;
    if(!unreserved(found))result=homeReceipt(found,project,prior.id);
  }
  if(result){
    if(!stopped(result.status))open(result);
  }else{
    sessionStorage.setItem(key,JSON.stringify(entry));
    try{result=await followStart(props.request,{...(previous||fresh),version:entry.version},entry,owns,open);}
    catch(error){
      rememberError(key,entry,error);
      if(current())await state.reload();
      throw error;
    }
  }
  const active=owns();
  if(current()||saved(key).opened)settle(scope,entry,result,props);
  if(active&&stopped(result.status))throw Error("发送未完成，已保留草稿。");
}

function submitDraft(state,props){
  const trimmed=(props.draft||"").trim();
  const side=/^\/btw(?:\s+([\s\S]*))?$/i.exec(trimmed);
  if(side||trimmed==="/doctor"){
    const detail={project:state.setup.target||""};
    if(side)Object.assign(detail,{question:(side[1]||"").trim(),model:state.setup.model||""});
    props.onDraft("");
    window.dispatchEvent(new CustomEvent(side?"sciauto-open-side-chat":"sciauto-open-doctor",{detail}));
    return;
  }
  const local=/^\/(terminal|clear|compact|handoff|permissions|vibe-init)(?:\s+([\s\S]*))?$/i.exec(trimmed);
  const cmd=local?.[1].toLowerCase();
  const label=cmd==="vibe-init"?"正在初始化 Vibe Research 标准目录…":cmd?"正在处理会话命令…":"正在创建科研会话…";
  return state.operation.run(label,async active=>{
    const setupKey="sciauto.home."+state.scope,draftKey="sciauto.draft."+state.scope;
    const initial=sessionStorage.getItem(setupKey);
    const current=()=>active()&&sessionStorage.getItem(setupKey)===initial&&(sessionStorage.getItem(draftKey)||"")===props.draft;
    const project=state.setup.target||(await ensureDefaultProjectOnce(props.request))?.id;
    if(!current())return;
    requireReceipt(hasId(project));
    if(local)return runCommand(cmd,(local[2]||"").trim(),project,state,props,current);
    if(!state.setup.target)state.update({target:project});
    return startDraft(state,props,active,project);
  });
}

function usePendingHome(scope,props,fail){
  R.useEffect(()=>{
    let live=true,timer,missing=0;
    const key="sciauto.intent."+scope,entry=saved(key);
    if(!entry.id||!Object.hasOwn(entry,"setup"))return;
    function retry(){
      if(!live||!sameDraft(key,entry,scope))return;
      if(++missing<=20)timer=setTimeout(check,750);
      else fail("仍未取得首发回执。草稿已保留，可刷新核对或用原内容重试。");
    }
    async function check(){
      let result;
      try{result=await props.request("home-status",{project:entry.project,intent:entry.id});}
      catch(error){if(live && error.status===403)fail(error.message);else retry();return;}
      if(!live||!sameDraft(key,entry,scope))return;
      if(unreserved(result)){retry();return;}
      try{homeReceipt(result,entry.project,entry.id);}catch(error){fail(error.message);return;}
      settle(scope,entry,result,props);
      if(stopped(result.status)){fail("发送未完成，已保留草稿。");return;}
      if(entry.opened)return;
      if(!completed(result.status))sessionStorage.setItem(key,JSON.stringify({...entry,opened:true}));
      props.openChat(result);
    }
    check();return ()=>{live=false;clearTimeout(timer);};
  },[scope]);
}

function canSend(state,draft){
  const trimmed=draft.trim();
  if(!state.disabled && /^\/(btw|doctor|vibe-init|compact|handoff|terminal|clear|permissions)(?:\s|$)/i.test(trimmed))return true;
  return !state.disabled && Boolean(trimmed || state.setup.files.length)
    && (state.catalog.items.some(m=>m.id===state.setup.model)||hasPendingDraft(state.scope));
}

function useHome(props){
  const {project,nav,request}=props,scope=project?.id || "home";
  const [setup,update,forget]=useSetup(scope,project?.id || nav.projects[0]?.id || "");
  const [ensuredProject,setEnsuredProject]=R.useState(null);
  const operation=useOperation(),[catalog,reload]=useCatalogue(request,setup.target);

  const stage=setup.stage||(setup.model?"locked":"balanced");
  R.useEffect(()=>{
    if(operation.pending||catalog.project!==setup.target||stage==="locked")return;
    const id=catalog.recommendations?.[stage]?.model || "";
    if(id!==setup.model&&!hasPendingDraft(scope)){
      const row=catalog.items.find(m=>m.id===id);
      update({stage,model:id,options:row?defaultOptionsFor(row):undefined});
    }
  },[catalog,setup.target,stage,setup.model,operation.pending,scope,props.draft]);

  // Auto-select or create default project when home has no target project
  R.useEffect(()=>{
    let live=true;
    if(project?.id){
      if(setup.target!==project.id)update({target:project.id});
      return;
    }
    if(setup.target && (nav.projects.some(p=>p.id===setup.target) || ensuredProject?.id===setup.target))return;
    if(nav.projects.length>0){
      update({target:nav.projects[0].id});
      return;
    }
    ensureDefaultProjectOnce(request).then(created=>{
      if(live && created?.id){
        setEnsuredProject(created);
        update({target:created.id});
      }
    }).catch(()=>{});
    return ()=>{live=false;};
  },[project?.id,nav.projects.length]);

  usePendingHome(scope,props,operation.fail);
  const skills=useSkills(request,setup.target,operation.fail);
  const members=useMembers(setup,update,operation,props.folderSignal,request);
  const allProjects=ensuredProject&&!nav.projects.some(p=>p.id===ensuredProject.id)?[ensuredProject,...nav.projects]:nav.projects;
  const target=allProjects.find(p=>p.id===setup.target);
  const disabled=Boolean(operation.pending) || target?.role==="reader";
  const tasks=nav.tasks.filter(t=>target?t.project===target.id:t.personal);
  const [pickChat,setCommandChat]=R.useState("");
  const commandChat=tasks.some(t=>t.id===pickChat)?pickChat:tasks.length===1?tasks[0].id:"";
  return {commandChat,setCommandChat,target,projects:allProjects,scope,setup,update,forget,operation,catalog,reload,skills,members,disabled,tasks};
}

function AttachmentChips({files,disabled,remove}){
  if(!files.length)return null;
  return h("div",{className:"flex flex-wrap gap-1.5 px-3 pt-2"},files.map((f,i)=>
    h(Button,{type:"button",variant:"secondary",size:"sm",key:i,disabled,
      className:"h-7 max-w-full gap-1.5 rounded-full px-2.5 text-xs",
      "aria-label":"移除附件 "+(f.name||f.path),
      onClick:()=>remove(i)},
      h("span",{className:"rounded bg-background/70 px-1 py-0.2 font-mono text-[10px] font-semibold"},inferBadge(f)),
      h("span",{className:"max-w-44 truncate"},f.name||f.path),
      f.size!=null&&h("span",{className:"font-mono text-[10px] tabular-nums text-muted-foreground"},formatBytes(f.size)),
      h("span",{className:"text-muted-foreground"},"×"))));
}

function NativeFiles({input,disabled,upload}){
  function selected(event){
    const files=Array.from(event.target.files);
    event.target.value="";
    if(files.length)upload(files);
  }
  return h("input",{type:"file",multiple:true,hidden:true,ref:input,disabled,
    accept:".pdf,.png,.jpg,.jpeg,.webp,.csv,.tsv,.sav,.xlsx,.docx,.tex,.typ,.bib,.md,.txt,.json,.py,.r,.ipynb,*/*",
    onChange:selected});
}

function watchMentions(request,search,publish){
  if(search.args.query==null||typeof request!=="function"){publish(null);return;}
  const controller=new AbortController(),{signal}=controller;
  const timer=setTimeout(async()=>{
    try{
      const {items}=await request("lab-resources",search,signal);
      if(!signal.aborted&&Array.isArray(items))publish({search,items});
    }catch{ /* Local task suggestions work without the resource service. */ }
  },120);
  return ()=>{clearTimeout(timer);controller.abort();};
}

function useSuggestions(trigger,{request,project,setup,chat=""}){
  const char=trigger?.char,query=char==="@"?trigger.query:null,target=project||setup?.target||"";
  R.useEffect(()=>{if(char==="/")window.dispatchEvent(new Event("sciauto-skills-changed"));},[char]);
  // A fresh identity also distinguishes returning to the same query after a switch.
  const search=R.useMemo(()=>({
    project:target,op:"r16-mentions",args:{query,chat,limit:14},
  }),[request,target,chat,query]);
  const [result,publish]=R.useState(null);
  R.useEffect(()=>watchMentions(request,search,publish),[search,request]);
  return result?.search===search?result.items:[];
}

function useEditorDraft(editor,draft,onDraft){
  const state=R.useRef({text:draft,composing:false,pending:null}).current;
  function changed(value){state.text=value;onDraft(value);}
  function display(value,append){
    state.text=value;
    editor.current?.setText(value,append);
  }
  R.useLayoutEffect(()=>{
    if(state.text===draft)return;
    const append=draft.startsWith(state.text);
    if(state.composing){state.pending={base:state.text,draft,append};return;}
    state.pending=null;
    display(draft,append);
  },[draft,editor]);
  function finishComposition(){
    state.composing=false;
    const pending=state.pending;
    if(!pending)return;
    queueMicrotask(()=>{
      if(state.pending!==pending||state.composing||!editor.current)return;
      state.pending=null;
      const value=pending.append?state.text+pending.draft.slice(pending.base.length):pending.draft;
      display(value,pending.append);
      onDraft(value);
    });
  }
  return {changed,start:()=>{state.composing=true;},end:finishComposition};
}

function EditorField({editor,draft,onDraft,state,form,remember}){
  const [trigger,show]=R.useState(null),panel=R.useRef(null);
  const fuzzyMentions=useSuggestions(trigger,state);
  const {changed,start,end}=useEditorDraft(editor,draft,onDraft);
  const close=()=>show(null);
  function pick(row){
    if(!editor.current)return;
    if(row.kind==="fuzzy-mention")editor.current.applyMentionToken(row.mentionToken);
    else{remember(row);editor.current.applyPick(row);}
    close();
  }
  return h("div",{className:"contents",onCompositionStartCapture:start,onCompositionEndCapture:end},
    trigger && h(Suggestions,{ref:panel,sections:sections(trigger,state.tasks,state.skills,fuzzyMentions),
      term:trigger.key+" "+trigger.query,onPick:pick,onDismiss:close}),
    h(Editor,{ref:editor,initialText:draft,placeholder:state.placeholder||"输入研究问题，/ 调用命令，@ 引用上下文…",onTextChange:changed,
      onTriggerChange:show,onSubmit:()=>form.current.requestSubmit(),onPanelKey:e=>panel.current?.handleKeyDown(e) || false,
      onBlur:close,onAddFiles:state.disabled?undefined:state.members.upload}));
}

function fileDrop(event,upload){
  if(!event.dataTransfer.files.length)return;
  event.preventDefault();
  if(upload)upload(Array.from(event.dataTransfer.files));
}

function EditorForm({state,props}){
  const {setup,update,members,disabled}=state;
  const form=R.useRef(null),input=R.useRef(null),available=canSend(state,props.draft);
  function remember(row){if(row.kind==="skill")update(old=>({skills:{...old.skills,[row.slug]:row.stamp}}));}
  function submit(e){e.preventDefault();if(available)submitDraft(state,props);}
  return h("div",{className:"relative z-10 -mt-6"},h("form",{ref:form,onSubmit:submit,
    onDragOver:e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault();},
    onDrop:e=>fileDrop(e,disabled?null:members.upload),
    className:"relative w-full rounded-3xl border bg-chat-input py-1 shadow-sm"},
    h(AttachmentChips,{files:setup.files,disabled,remove:i=>update({files:setup.files.filter((_,j)=>j!==i)})}),
    h(NativeFiles,{input,disabled,upload:members.upload}),h(EditorField,{...props,state:{...state,request:props.request},form,remember}),
    h(HomeControls,{locked:disabled,available,catalog:state.catalog,setup,update,request:props.request,
      reload:state.reload,upload:()=>input.current.click(),member:()=>members.show("file"),skills:state.skills,
      tasks:state.tasks,host:props.nav.host,pickMenu:row=>{remember(row);props.editor.current.insertMention(row);}})));
}

export function HomeEditor(props){
  const state=useHome(props),{target,projects,members,setup,update,operation}=state,{nav,request}=props;
  const missing=setup.model && !state.catalog.items.some(row=>row.id===setup.model);
  const error=operation.error || state.catalog.error || (missing?"所选型号当前不可用，请重新选择。":"");
  const message=error || operation.pending || operation.notice;
  return h(R.Fragment,null,h(ContextStrip,{host:nav.host,projects,project:target,folder:setup.folder,
    disabled:Boolean(operation.pending),pickProject:members.select,pickFolder:()=>members.show("folder"),clearFolder:()=>update({folder:null})}),
    /^\/(compact|handoff|permissions)(?:\s|$)/i.test(props.draft||"")&&h("label",null,"目标会话 ",h(StudioSelect,{value:state.commandChat,onChange:e=>state.setCommandChat(e.target.value)},h("option",{value:""},"选择会话"),state.tasks.map(t=>h("option",{key:t.id,value:t.id},t.title)))),
    h(EditorForm,{state,props}),
    message && h("p",{role:error?"alert":"status",className:"px-3 pt-2 text-sm"},message),
    members.picker && h(MemberPicker,{mode:members.picker,projects,project:target,request,done:members.picked,close:()=>members.show("")}));
}

export {AddMenu,NativeFiles,AttachmentChips,EditorField,fileDrop,submitDraft,followStart,useHome};
