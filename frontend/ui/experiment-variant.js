// Variant approval is only for the steps in this temporary copy. It cannot resume the original DAG.
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {checkedZip} from "./workflow-recompute.js";
import {digest} from "./figure-package.js";

const React=react(),h=React.createElement;
const python="sciauto_run_python",read="sciauto_read_file";
const row="flex min-w-0 flex-wrap items-center gap-1.5",muted="text-[11px] text-muted-foreground";
const text=v=>typeof v==="string" && !!v.trim();
const hash=v=>text(v) && /^[a-f0-9]{64}$/.test(v);
const identifier=v=>text(v) && /^[a-f0-9]{32}$/.test(v);
const natural=v=>Number.isSafeInteger(v) && v>=0;
const array=(items,test)=>Array.isArray(items) && items.every(test);
const distinct=items=>items.length===new Set(items).size;
const paths=items=>array(items,text) && distinct(items);
const sameSet=(a,b)=>a.length===b.length && distinct(a) && b.every(key=>a.includes(key));
const field=p=>p.node+"."+p.name;
const check=ok=>{if(!ok)throw Error("未能核对副本回执");};

export function OutputProtection({value}) {
  const files=paths(value.paths)?value.paths:[];
  return h("div",{"data-output-protection":"blocked",className:muted,role:"status",style:{overflowWrap:"anywhere"}},
    h("p",null,files.length?"原实验输出受保护，已阻止直接运行。":"无法确认原件是否安全，已阻止直接运行。请刷新流程后核对。"),
    files.length>0 && h("p",null,files.join("、")),
    h("p",null,"核对原实验后，可在临时副本中预览参数并单独审批运行。"));
}

// Preserve decimal text, including differences too small to survive a JS Number roundtrip.
function decimal(value) {
  check(text(value) && value.length<=768);
  const parts=/^(-?(?:0|[1-9]\d*))(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(value);
  check(parts);
  const [,whole,fraction="",exponent="0"]=parts;
  const power=Number(exponent)-fraction.length;
  check(Math.abs(power)<=1024);
  return {digits:BigInt(whole+fraction),power};
}

function exactDelta(before,after,delta) {
  const values=[before,after,delta].map(decimal);
  const min=Math.min(...values.map(v=>v.power));
  const [a,b,d]=values.map(v=>v.digits*10n**BigInt(v.power-min));
  return b-a===d;
}

function literal(kind,value) {
  if (kind==="bool") return value==="true" || value==="false";
  if (kind==="int") return text(value) && /^-?(?:0|[1-9]\d*)$/.test(value) && Number.isSafeInteger(Number(value));
  try {return kind==="float" && exactDelta(value,String(Number(value)),"0");}
  catch {return false;}
}

const equivalent=(p,a,b)=>p.kind==="bool"?a===b:Number(a)===Number(b);
function valuesFor(parameters,edits) {
  const changed={};
  for (const p of parameters) {
    const raw=edits[field(p)] ?? p.value;
    if (!literal(p.kind,raw)) return null;
    if (equivalent(p,p.value,raw)) continue;
    if (!Object.hasOwn(changed,p.node)) changed[p.node]={};
    changed[p.node][p.name]=raw;
  }
  return changed;
}

function validParameter(p,tools) {
  return tools.get(p?.node)===python && text(p.name) && /^[a-z][a-z0-9_]*$/.test(p.name) && literal(p.kind,p.value);
}

function changeValues(changes,parameters) {
  check(Array.isArray(changes) && distinct(changes.map(field)));
  const edits={};
  for (const change of changes) {
    const p=parameters.find(item=>field(item)===field(change));
    check(p && change.before===p.value && literal(p.kind,change.after));
    check(!equivalent(p,p.value,change.after));
    edits[field(p)]=change.after;
  }
  return edits;
}

function checkRequested(plan,request,prior) {
  const edits=changeValues(plan.changes,plan.parameters);
  if (prior) {
    const fields=values=>values.map(p=>[p.node,p.name,p.kind,p.value]).sort();
    check(JSON.stringify(fields(plan.parameters))===JSON.stringify(fields(prior.parameters)));
  }
  const count=Object.values(request).reduce((n,entries)=>n+Object.keys(entries).length,0);
  check(plan.changes.length===count);
  for (const change of plan.changes) {
    const p=plan.parameters.find(item=>field(item)===field(change));
    const value=request[p.node]?.[p.name];
    check(text(value) && equivalent(p,value,change.after));
    check(plan.nodes.some(n=>n.id===p.node));
  }
  return edits;
}

function validStep(node,tools) {
  if (!text(node?.id) || node.tool!==tools.get(node.id) || !paths(node.inputs) || !paths(node.outputs)) return false;
  if (![undefined,"local"].includes(node.environment)) return false;
  if (node.tool===read) return !node.code && !node.outputs.length;
  return validPython(node);
}

function validPython({tool,outputs,code,execution}) {
  return tool===python && outputs.length>0 && text(code) && natural(execution?.timeoutSec) && execution.timeoutSec>0 &&
    (execution.transport===undefined || execution.transport==="host");
}

const platforms={win32:"Windows",linux:"Linux",darwin:"macOS",other:"其他平台"};
const visibility={unset:"未设置",disabled:"已禁用",configured:"已配置"};
const digestLabels={environmentSha256:"环境快照",launcherStamp:"启动器标识",launcherPathSha256:"启动器路径",
  executableSha256:"解释器文件",condaSha256:"Conda 元数据",cudaConfigSha256:"CUDA 配置"};

function validConda({condaStatus,condaCount,condaSha256}) {
  if (condaStatus==="present") return natural(condaCount) && condaCount>0 && hash(condaSha256);
  if (condaSha256!==null) return false;
  if (condaStatus==="absent") return condaCount===0;
  return condaStatus==="unverified" && condaCount===null;
}

function checkEnvironment(env) {
  check(env.schemaVersion===1 && validConda(env));
  check(text(env.platform) && Object.hasOwn(platforms,env.platform));
  check(text(env.cudaVisibility) && Object.hasOwn(visibility,env.cudaVisibility));
  check(env.pythonVersion===null || (text(env.pythonVersion) && /^\d+\.\d+\.\d+$/.test(env.pythonVersion)));
  for (const key of Object.keys(digestLabels)) if (key!=="condaSha256") check(hash(env[key]));
}

// dag_receipts.digest uses sorted keys, compact UTF-8 JSON and no ASCII escaping.
// This v1 snapshot contains only scalar fields with ASCII keys.
async function verifySnapshot({environment}) {
  const {environmentSha256,...fields}=environment;
  const canonical=JSON.stringify(fields,Object.keys(fields).sort());
  check(await digest(new TextEncoder().encode(canonical))===environmentSha256);
}

function checkIsolation({schemaVersion,inputBytes,originalBytes,chunkBytes,digest,policy}) {
  check(schemaVersion===1 && policy==="declared-local-v1" && digest==="sha256" && chunkBytes===1048576);
  check(natural(inputBytes) && natural(originalBytes) && natural(inputBytes+originalBytes));
}

function checkReview({environment,isolation,bytes,nodes}) {
  checkEnvironment(environment);
  check(environment.condaStatus!=="unverified");
  checkIsolation(isolation);
  check(bytes===isolation.inputBytes+isolation.originalBytes);
  for (const node of nodes) {
    if (node.tool!==python) continue;
    check([node.launcherStamp,node.execution.identity].every(stamp=>stamp===environment.launcherStamp));
  }
}

// Only historical entries from before copy evidence was recorded may omit both objects.
const legacy=row=>!Object.hasOwn(row,"environment") && !Object.hasOwn(row,"isolation");
function checkReceipt(result,plan) {
  if (!plan && legacy(result)) return;
  checkEnvironment(result.environment);
  checkIsolation(result.isolation);
  if (!plan) return;
  for (const field of ["environment","isolation"]) {
    const reviewed=plan[field],observed=result[field];
    check(sameSet(Object.keys(reviewed),Object.keys(observed)));
    check(Object.keys(reviewed).every(k=>reviewed[k]===observed[k]));
  }
}

function validatePlan(plan,{context,evidence,source}) {
  const tools=new Map(context.graph.nodes.map(n=>[n.id,n.tool]));
  check(plan.workflowId===source && plan.workflowRevision===evidence.sourceWorkflowRevision);
  check(identifier(plan.reviewId) && natural(plan.bytes) && paths(plan.largeReferences));
  check(array(plan.parameters,p=>validParameter(p,tools)) && distinct(plan.parameters.map(field)));
  check(array(plan.nodes,n=>validStep(n,tools)) && paths(plan.kept));
  check(sameSet([...plan.nodes.map(n=>n.id),...plan.kept],[...tools.keys()]));
  verifyFiles(plan,evidence);
  checkReview(plan);
}

function verifyFiles(plan,evidence) {
  const outputs=plan.nodes.flatMap(n=>n.outputs);
  check(outputs.length && paths(plan.protectedFiles) && sameSet(outputs,plan.protectedFiles));
  check(sameSet(outputs,Object.keys(plan.verifiedOutputs)));
  for (const node of plan.nodes) {
    const expected=evidence.outputs.filter(o=>o.node===node.id);
    check(sameSet(node.outputs,expected.map(o=>o.path)));
    check(expected.every(o=>plan.verifiedOutputs[o.path]===o.sha256));
  }
}

function validMetric(m,evidence) {
  const output=evidence.outputs.find(o=>o.node===m.node && o.path===m.path);
  return output && evidence.metrics.some(entry=>entry.node===m.node && entry.metric===m.metric &&
    entry.unit===m.unit && entry.sourceSha256===output.sha256) && exactDelta(m.before,m.after,m.delta);
}

function validResult(result,evidence,plan) {
  checkReceipt(result,plan);
  const ms=v=>v===null || natural(v);
  check(identifier(result.id) && hash(result.archiveSha256) && text(result.createdAt) && Number.isFinite(Date.parse(result.createdAt)));
  check(ms(result.cost.originalMs) && ms(result.cost.variantMs));
  const files=result.outputs.map(o=>o.path);
  check(files.length && distinct(files));
  checkMetrics(result.metrics,evidence,files);
  checkOriginals(result.outputs,evidence);
}

function checkMetrics(metrics,evidence,files) {
  check(array(metrics,m=>files.includes(m.path) && validMetric(m,evidence)));
  check(distinct(metrics.map(m=>m.path)));
}

function checkOriginals(outputs,evidence) {
  for (const out of outputs) {
    const original=evidence.outputs.find(o=>o.path===out.path);
    check(original && original.sha256===out.beforeSha256 && hash(out.afterSha256));
  }
}

function validatedRun(result,plan,evidence) {
  validResult(result,evidence,plan);
  const fields=items=>items.map(c=>[c.node,c.name,c.before,c.after]);
  check(JSON.stringify(fields(result.changes))===JSON.stringify(fields(plan.changes)));
  check(sameSet(result.outputs.map(o=>o.path),plan.protectedFiles));
  return {phase:"result",result};
}

async function query({context,evidence},action,params) {
  const {session,project,request,workflow}=context;
  const scope={workflowId:workflow.id,workflowRevision:workflow.workflowRevision,versionId:evidence.versionId};
  const args={action:"workflow-experiment-variant-"+action,chat:session.id,...scope,...params};
  const data=await request("lab-resources",{op:"r18-front",project:project.id,args});
  check(data?.ok===true && Object.keys(scope).every(key=>data[key]===scope[key]));
  return data;
}

async function preview(props,changes,prior) {
  const {plan,recent}=await query(props,"preview",{changes});
  validatePlan(plan,props);
  const edits=checkRequested(plan,changes,prior);
  check(Array.isArray(recent) && recent.length<=5 && distinct(recent.map(item=>item.id)));
  for (const result of recent) {
    validResult(result,props.evidence);
    changeValues(result.changes,plan.parameters);
  }
  // The run receipt must later match every field of this verified preview.
  await Promise.all([plan,...recent.filter(item=>!legacy(item))].map(verifySnapshot));
  return {phase:"preview",plan,recent,edits,changes};
}

async function approve(props,{plan,changes}) {
  const approval={reviewId:plan.reviewId,nodes:plan.nodes.map(n=>n.id)};
  const {result}=await query(props,"run",{changes,approval});
  return validatedRun(result,plan,props.evidence);
}

async function download(props,result,current) {
  const file=await query(props,"result",{resultId:result.id});
  check(file.name==="variant-"+result.id+".zip");
  const blob=await checkedZip(file,result);
  if (current()) check(props.context.downloads.enqueueExport(file.name,blob,"application/zip"));
  return "已加入下载队列。";
}

const initial={phase:"idle"};
function useLock({context:{pending,setVariantBusy},active}) {
  const lock=React.useRef(null),rendered=React.useRef(null);
  const marker={};
  rendered.current=marker;
  const current=()=>rendered.current===marker && active() && !lock.current;
  function release() {
    if (lock.current?.run) {
      if (pending.current===lock.current) pending.current=false;
      setVariantBusy(false);
    }
    lock.current=null;
  }
  React.useLayoutEffect(()=>()=>{rendered.current=null;release();},[]);
  function acquire(kind) {
    const ticket={run:kind==="run"};
    lock.current=ticket;
    if (ticket.run) {
      pending.current=ticket;
      setVariantBusy(true);
    }
    return ()=>lock.current===ticket;
  }
  function cancel() {
    if (pending.current || rendered.current!==marker) return false;
    release();
    rendered.current=null;
    return true;
  }
  return {current,acquire,release,rendered,cancel};
}

function useVariant(props) {
  const {context:{downloads,graph}}=props;
  const [state,setState]=React.useState(initial);
  const {current,acquire,release,rendered,cancel}=useLock(props);
  function close() {
    if (cancel()) setState(initial);
  }
  async function perform(kind,operation) {
    if (!current()) return;
    const live=acquire(kind);
    setState({...state,busy:kind,error:"",notice:""});
    const next=await dispatch(kind,operation,live,state);
    if (!live()) return;
    release();
    setState(next);
  }
  function edit(key,value) {
    if (!current()) return;
    rendered.current=null;
    setState({...state,phase:"edited",edits:{...state.edits,[key]:value},error:"",notice:""});
  }
  const changes=state.plan && valuesFor(state.plan.parameters,state.edits);
  return {state,edit,close,changes,graph,
    open:()=>perform("preview",()=>preview(props,{})),
    refresh:()=>changes && perform("preview",()=>preview(props,changes,state.plan)),
    run:()=>perform("run",()=>approve(props,state)),
    save:downloads?.enqueueExport && (result=>perform("download",live=>download(props,result,live)))};
}

async function dispatch(kind,operation,live,state) {
  try {
    const next=await operation(live);
    return kind==="download"?{...state,notice:next,error:""}:next;
  } catch {
    if (kind==="download") return {...state,error:"下载包未通过校验或无法加入下载队列，请重试。"};
    if (kind==="run") return {phase:"error",error:"未核实副本运行结果。请重新打开并检查最近记录，勿重复运行。"};
    return {...state,phase:state.plan?"edited":"error",error:"预览未通过核对，请检查参数、原实验文件和运行环境后重试。"};
  }
}

const button=(id,title,run,disabled,variant="outline")=>h(Button,{"data-variant-action":id,type:"button",size:"sm",
  variant,disabled:!!disabled,onClick:run},title);
const typeNames={int:"整数",float:"浮点数",bool:"布尔值"};

function Parameters({view}) {
  const {state:{plan,busy,edits,phase},edit,changes}=view;
  return h("div",{className:"space-y-1"},
    plan.parameters.map(p=>h("label",{key:field(p),className:row},
      h("span",null,field(p)," · ",typeNames[p.kind]," · 原值 ",p.value),
      h("input",{"aria-label":field(p),"data-variant-param":field(p),disabled:!!busy,type:"text",
        className:"min-w-0 flex-1 font-mono text-xs",value:edits[field(p)] ?? p.value,
        placeholder:p.kind==="bool"?"true / false":p.value,onInput:e=>edit(field(p),e.target.value)}))),
    !changes && h("p",{role:"alert"},"请按原类型输入有效数字或 true / false。"),
    phase==="edited" && button("preview","重新预览改动",view.refresh,busy || !changes));
}

function Changes({items}) {
  return items.length?items.map(c=>h("p",{key:field(c),"data-variant-change":field(c)},field(c)," · ",c.before," → ",c.after)):
    h("p",null,"沿用原参数，在副本中重新运行。");
}

function Step({node,graph}) {
  const gate=graph.nodes.find(n=>n.id===node.id)?.requiresHumanApproval;
  return h("div",{"data-variant-node":node.id,className:"space-y-1"},
    h("strong",null,node.id," · ",node.tool===python?"本机 Python · 超时 "+node.execution.timeoutSec+" 秒":"读取文件"),
    gate && h("p",{"data-variant-gate":node.id},"人工断点 · 下方确认仅授权本次副本步骤，原流程断点保留。"),
    h("p",null,"输入 · ",node.inputs.join("、") || "无"),
    node.outputs.length>0 && h("p",null,"输出 · ",node.outputs.join("、")),
    node.code && h("pre",{"data-variant-code":node.id,"aria-label":node.id+" 副本脚本原文",tabIndex:0,
      className:"max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-background p-2 font-mono text-[11px]"},node.code));
}

function Approval({view}) {
  const {plan,busy}=view.state;
  return h("div",{className:"space-y-1.5"},
    h(Changes,{items:plan.changes}),
    h("p",null,"本次涉及 ",plan.bytes," 字节 · 待运行 ",plan.nodes.length," 个步骤"),
    h(CopyEvidence,{key:plan.reviewId,receipt:plan,preview:true}),
    h("p",{"data-variant-kept":"true"},"保留原结果的步骤 · ",plan.kept.join("、") || "无"),
    plan.protectedFiles.map(path=>h("p",{key:path,"data-variant-protected":path},"保护原件 · ",path)),
    plan.largeReferences.length>0 && h("p",null,"大文件引用 · ",plan.largeReferences.join("、")),
    plan.nodes.map(node=>h(Step,{node,key:node.id,graph:view.graph})),
    h("p",null,"仅批准上述全部步骤在临时副本运行一次，不回写原件。本机 Python 未使用沙箱，仅运行可信脚本。"),
    button("run","确认在副本运行",view.run,busy,"secondary"));
}

const duration=ms=>ms===null?"未记录":ms+" 毫秒";
const fingerprint=(key,sha)=>h("span",{"data-variant-hash":key,className:"font-mono",style:{userSelect:"all"}},sha);

function Snapshot({env}) {
  const conda=env.condaStatus==="present"?env.condaCount+" 项":env.condaStatus==="absent"?"未检出":"未核实";
  return h("details",{"data-variant-environment":"true","data-platform":env.platform,
    "data-python-version":env.pythonVersion ?? "","data-conda-status":env.condaStatus,
    "data-conda-count":env.condaCount ?? "","data-cuda-visibility":env.cudaVisibility},
    h("summary",{className:"cursor-pointer"},"环境快照 · ",platforms[env.platform]," · Python ",env.pythonVersion ?? "未核实",
      " · Conda ",conda," · CUDA ",visibility[env.cudaVisibility]),
    h("p",null,"仅核对本次副本使用的本机配置。原实验完整环境、GPU 可用性和独立复现均未验证。"),
    Object.entries(digestLabels).map(([key,label])=>env[key] && h("p",{key},label," · ",fingerprint(key,env[key]))));
}

function CopyEvidence({receipt,preview=false}) {
  if (legacy(receipt)) return h("p",{"data-variant-integrity":"legacy",className:muted},
    "旧版结果中的输入和原件大小、隔离策略及环境快照均未记录。");
  const {inputBytes,originalBytes,chunkBytes}=receipt.isolation;
  return h("div",{"data-variant-integrity":preview?"preview":"result","data-chunk-bytes":chunkBytes,
    className:muted+" min-w-0",style:{overflowWrap:"anywhere"}},
    h("p",null,"输入 ",h("span",{"data-variant-bytes":"input"},inputBytes)," 字节 · 原件 ",
      h("span",{"data-variant-bytes":"original"},originalBytes)," 字节"),
    h("p",{"data-variant-checks":"true"},preview?"将按流式 SHA-256 核对":"已完成流式 SHA-256 核对",
      " · 输入只读 · 仅允许声明输出"),
    h(Snapshot,{env:receipt.environment}));
}

function Comparison({view,result}) {
  return h("div",{className:"space-y-1"},
    h(Changes,{items:result.changes}),
    result.metrics.map(m=>h("p",{key:m.path,"data-variant-metric":m.node+"."+m.metric,"data-variant-path":m.path},
      m.node," · ",m.metric," (",m.unit,") · ",m.before," → ",m.after," · 差值 ",m.delta," · ",m.path)),
    result.metrics.length<result.outputs.length &&
      h("p",{role:"status"},"指标或样本范围无法比较，请核对原始输出。"),
    h("p",{"data-variant-cost":"true"},"本次相关 Python 步骤回执合计 · 原实验 ",duration(result.cost.originalMs),
      " · 副本 ",duration(result.cost.variantMs)," · 墙钟耗时未知"),
    h(CopyEvidence,{key:result.id,receipt:result}),
    result.outputs.map(o=>h("div",{key:o.path,"data-variant-output":o.path},
      h("p",null,o.path),h("p",null,"原件 · ",fingerprint("beforeSha256",o.beforeSha256)),
      h("p",null,"副本 · ",fingerprint("afterSha256",o.afterSha256)))),
    h("p",null,"归档 · ",fingerprint("archiveSha256",result.archiveSha256)),
    view.save && button("download","下载对比包",()=>view.save(result),view.state.busy));
}

function Recent({view}) {
  const {recent}=view.state;
  return recent?.length>0 && h("div",{"data-variant-recent":"true"},
    h("strong",null,"最近的副本结果 · ",recent.length),
    recent.map(result=>h("details",{key:result.id,"data-variant-result":result.id},
      h("summary",{className:muted+" cursor-pointer"},result.createdAt," · ",result.id.slice(0,10)),
      h(Comparison,{view,result}))));
}

const progress={preview:"正在预览…",run:"正在运行副本，请勿重复提交…",download:"正在核对对比包…"};
export function ExperimentVariant(props) {
  const view=useVariant(props);
  const {phase,plan,result,busy,error,notice}=view.state;
  if (phase==="idle" && !busy) return button("open","参数派生与安全重跑",view.open);
  return h("div",{"data-experiment-variant":phase,"aria-busy":!!busy,className:"min-w-0 space-y-1.5 border-l-2 pl-3",
    style:{overflowWrap:"anywhere"}},
    h("div",{className:row},h("strong",null,"参数派生与安全重跑"),button("close","关闭预览",view.close,busy==="run")),
    busy && h("p",{role:"status"},progress[busy]),error && h("p",{role:"alert"},error),
    notice && h("p",{role:"status"},notice),
    plan && h(Parameters,{view}),
    phase==="preview" && h(Approval,{view}),
    result && h("div",{"data-variant-result":result.id},h("strong",null,"副本结果 · ",result.createdAt),
      h(Comparison,{view,result})),
    h(Recent,{view}));
}
