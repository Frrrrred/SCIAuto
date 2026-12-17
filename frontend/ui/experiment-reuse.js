// Read-only, advisory checks. Only WorkflowBody owns execution and its approval receipts.
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {ExperimentVariant} from "./experiment-variant.js";

const React=react(),h=React.createElement;
const muted="text-[11px] text-muted-foreground";
const row="flex min-w-0 flex-wrap items-center gap-1.5";
const text=v=>typeof v==="string" && !!v.trim();
const hash=v=>typeof v==="string" && /^[0-9a-f]{64}$/.test(v);
const nodeId=v=>typeof v==="string" && /^[A-Za-z][A-Za-z0-9_-]{0,47}$/.test(v);
const workflowId=v=>typeof v==="string" && /^[A-Za-z][A-Za-z0-9_-]{0,63}$/.test(v);
const roleName={compute:"计算输出",write:"辅助写入"};
const natural=v=>Number.isSafeInteger(v) && v>=0;
const statuses={eligible:"历史证据核对通过",different:"计算条件不同",changed:"原实验已有变化",unverified:"证据未核实"};
const reasons={structure:"步骤或工具不同",code:"脚本不同",inputs:"声明输入不同",outputs:"声明输出不同",
  parameters:"参数或类型不同",dependencies:"步骤依赖不同或文件传递顺序未明确",scope:"写入范围不同",template:"动态参数引用无法核实",
  unsupported:"声明或回执不支持核对",upstream:"原实验声明的输入或输出已变化",evidence:"执行证据不完整",
  runtime:"运行环境已变化或证据缺失",declaration:"声明不一致",coverage:"数据划分或样本范围无法核实"};

function itemValid(item) {
  return hash(item?.versionId) && workflowId(item.workflowId) && text(item.createdAt) && Number.isFinite(Date.parse(item.createdAt))
    && ["candidate","similar"].includes(item.match);
}

function validPage({items,offset,limit,total,scanned},expected) {
  if (offset!==expected || limit!==20 || !natural(total) || scanned!==Math.min(limit,total-offset)) return false;
  return Array.isArray(items) && items.length<=scanned && items.every(itemValid) &&
    new Set(items.map(i=>i.versionId)).size===items.length;
}

const metricHashes=["datasetSha256","splitSha256","sampleSha256","sourceSha256"];
const metricKeys=["node","metric","unit",...metricHashes];
function metricValid(m) {
  const label=v=>text(v) && !/[\r\n]/.test(v);
  return nodeId(m?.node) && label(m.metric) && label(m.unit) && metricHashes.every(key=>hash(m[key]));
}

function outputValid(o) {
  return nodeId(o?.node) && ["compute","write"].includes(o.role) && text(o.path) && hash(o.sha256);
}

function coversOutputs({metrics,outputs,cost}) {
  const computed=outputs.filter(o=>o.role==="compute");
  if (new Set(computed.map(o=>o.node)).size!==cost.computations) return false;
  // A digest alone can match more than one file. Compare multisets with node identity and multiplicity.
  const expected=computed.map(o=>o.node+":"+o.sha256).sort();
  const actual=metrics.map(m=>m.node+":"+m.sourceSha256).sort();
  return JSON.stringify(expected)===JSON.stringify(actual);
}

function validEvidence(data) {
  const {metrics,outputs,reviewId,sourceWorkflowRevision}=data;
  if (!hash(reviewId) || !hash(sourceWorkflowRevision) || !metrics.length || !metrics.every(metricValid)) return false;
  return outputs.every(outputValid) && new Set(outputs.map(o=>o.path)).size===outputs.length && coversOutputs(data);
}

function emptyEvidence({reviewId,sourceWorkflowRevision,metrics,outputs,cost}) {
  return reviewId===null && sourceWorkflowRevision===null && !metrics.length && !outputs.length &&
    cost.computations===0 && cost.historicalMs===null;
}

function validFields({cost,metrics,outputs,reasons}) {
  return [metrics,outputs,reasons].every(Array.isArray) && reasons.every(text) && natural(cost?.computations) &&
    (cost.historicalMs===null || natural(cost.historicalMs));
}

function validAssessment(data,item) {
  if (data.versionId!==item.versionId || !text(data.status) || !Object.hasOwn(statuses,data.status)) return false;
  if (!validFields(data)) return false;
  return data.status==="eligible" ? !data.reasons.length && validEvidence(data) : emptyEvidence(data);
}

function sameEvidence(a,b) {
  const values=report=>[report.reviewId,report.sourceWorkflowRevision,report.cost.computations,report.cost.historicalMs,
    report.metrics.map(m=>metricKeys.map(k=>m[k])),report.outputs.map(o=>[o.path,o.sha256,o.node,o.role])];
  return JSON.stringify(values(a))===JSON.stringify(values(b));
}

function metricLine(m) {
  return m.node+" · "+m.metric+" ("+m.unit+")  数据 "+m.datasetSha256+"  划分 "+m.splitSha256+
    "  样本 "+m.sampleSha256+"  来源 "+m.sourceSha256;
}

function sourceLines(data,item) {
  return ["SCIAuto 已核验本地结果引用（仅限声明的输入、输出与执行回执，未独立复现或核验当前依赖包）",
    "实验版本 "+item.versionId,"流程 "+item.workflowId,"流程修订 "+data.sourceWorkflowRevision,
    ...data.outputs.map(o=>roleName[o.role]+" "+o.node+" · "+JSON.stringify(o.path)+"  SHA-256 "+o.sha256)];
}

function citationBound(data,item,previous) {
  return sameEvidence(data,previous) && data.reference===[...sourceLines(data,item),
    "仅引用原实验范围，不代表新运行或独立复现","待审流程 "+data.workflowId+" "+data.workflowRevision,
    ...data.metrics.map(metricLine)].join("\n");
}

async function query({project,session,request,workflow},kind,extra) {
  const workflowId=workflow.id,workflowRevision=workflow.workflowRevision;
  const args={action:"workflow-experiment-"+kind,chat:session.id,workflowId,workflowRevision,...extra};
  const data=await request("lab-resources",{project:project.id,op:"r18-front",args});
  if (data?.ok!==true || data.workflowId!==workflowId || data.workflowRevision!==workflowRevision) throw Error();
  return data;
}

async function lookup(props,offset) {
  const page=await query(props,"candidates",{offset});
  if (!validPage(page,offset)) throw Error();
  return {page,phase:page.items.length?"candidates":"empty"};
}

function matchingNodes(outputs,graph) {
  const tools=new Map(graph.nodes.map(n=>[n.id,n.tool]));
  const expected={compute:"sciauto_run_python",write:"sciauto_write_file"};
  return outputs.every(o=>tools.has(o.node) && (!tools.get(o.node) || tools.get(o.node)===expected[o.role]));
}

function validFileOutputs(outputs,graph) {
  if (!Array.isArray(outputs) || !outputs.length) return false;
  if (!outputs.every(o=>outputValid(o) && o.role==="compute") || !matchingNodes(outputs,graph)) return false;
  return new Set(outputs.map(o=>o.path)).size===outputs.length;
}

function fileEvidence({status,reasons,copyEvidence},graph) {
  if (status!=="unverified" || reasons.length!==1 || reasons[0]!=="coverage") return null;
  return hash(copyEvidence?.sourceWorkflowRevision) && validFileOutputs(copyEvidence.outputs,graph)?copyEvidence:null;
}

async function assess(props,item,previous) {
  const args={versionId:item.versionId};
  if (previous) Object.assign(args,{purpose:"reference",reviewId:previous.reviewId});
  const result=await query(props,previous?"cite":"assess",args);
  if (!validAssessment(result,item) || !matchingNodes(result.outputs,props.graph)) throw Error();
  if (!previous || result.status!=="eligible") return {result,phase:result.status};
  if (!citationBound(result,item,previous)) throw Error();
  return {result,phase:"cited"};
}

function unstarted(node) {
  return ["ready","pending"].includes(node?.status) && !node.gateApproval && !node.historicalCount;
}

const emptyMap=value=>!Object.keys(value || {}).length;
function untouched(graph,w) {
  return graph?.status==="ready" && graph.reuseSupported!==false && graph.workflowId===w.id &&
    graph.workflowRevision===w.workflowRevision && emptyMap(graph.approvedGates) &&
    Array.isArray(graph.nodes) && graph.nodes.length===w.totalCount && graph.nodes.every(unstarted);
}

function unused(w) {
  return w.status==="ready" && w.doneCount===0 && w.totalCount>0 && !w.hasCompletedOutputs &&
    !w.gatedNodes?.length && !w.staleNodes?.length && emptyMap(w.unsettledNodes);
}

function sameChat({project,session,workflow}) {
  return project?.id && project.role!=="reader" && session?.id && workflow?.chatId===session.id;
}

function pristine({workflow:w,graph}) {
  return workflowId(w.id) && hash(w.workflowRevision) && unused(w) && untouched(graph,w);
}

export function ExperimentReuse(props) {
  if (!sameChat(props) || !pristine(props)) return null;
  const {project,session,workflow}=props;
  const key=JSON.stringify([project.id,project.role,project.generation,session.id,session.toolEventStream?.generation,
    workflow.id,workflow.workflowRevision]);
  return h(Preview,{...props,key,automatic:props.graph.hasExperimentHistory===true});
}

const idle={phase:"idle"};
async function previewResult(operation,base) {
  try {
    return {...base,...await operation()};
  } catch (err) {
    return {page:base.page,phase:"error",changed:err?.code==="experiment_review_changed"};
  }
}

function usePreview(props) {
  const [state,setState]=React.useState(idle);
  const view=React.useRef(null),pending=React.useRef(null);
  const marker={};
  view.current=marker;
  const active=()=>view.current===marker && !props.pending.current;
  function close() {
    if (!active()) return;
    pending.current=view.current=null;
    setState(idle);
  }
  async function read(phase,operation,base={}) {
    if (!active() || pending.current) return;
    const ticket={};
    pending.current=ticket;
    setState({...base,phase});
    const next=await previewResult(operation,base);
    if (pending.current!==ticket) return;
    pending.current=null;
    setState(next);
  }
  const search=offset=>read("loading",()=>lookup(props,offset));
  React.useLayoutEffect(()=>{
    if (props.automatic) search(0);
    return ()=>{pending.current=view.current=null;};
  },[]);
  const {page,item,result}=state;
  return {state,close,search,active:()=>active() && !pending.current,
    select:selected=>read("assessing",()=>assess(props,selected),{page,item:selected}),
    cite:()=>read("citing",()=>assess(props,item,result),{page,item,result})};
}

const button=(id,title,onClick,disabled=false,props={})=>h(Button,{type:"button",size:"sm",variant:"outline",
  "data-reuse-action":id,disabled,onClick,...props},title);
const progress={loading:"正在查找历史计算…",assessing:"正在核对原实验…",citing:"正在复核引用范围…"};

function Candidates({view,busy}) {
  const {page,item}=view.state;
  const {items,offset,scanned,total,limit}=page;
  return h(React.Fragment,null,
    h("div",{className:row},
      h("span",{className:muted},"本页查阅 ",scanned," 条历史记录 · 共 ",total," 条 · ",items.length," 个候选"),
      offset>0 && button("previous","上一页",()=>view.search(offset-limit),busy),
      offset+scanned<total && button("next","下一页",()=>view.search(offset+limit),busy)),
    items.length>0 && h("div",{className:"min-w-0 space-y-1",style:{maxHeight:"9rem",overflowY:"auto"}},
      items.map(option=>h("div",{key:option.versionId,className:row},
        button("assess","核对原实验",()=>view.select(option),busy,{"data-version-id":option.versionId,
          "data-match":option.match,"aria-pressed":item?.versionId===option.versionId,
          "aria-label":"核对原实验 "+option.workflowId+" "+option.versionId}),
        h("span",{className:"min-w-0 flex-1"},option.match==="candidate"?"候选":"相似流程"," · ",option.workflowId," · ",
          option.versionId.slice(0,10)," · ",option.createdAt)))));
}

function fingerprint(key,value) {
  return h("span",{"data-reuse-hash":key,className:"font-mono",style:{userSelect:"all"}},value);
}

function scope(m,i) {
  return h("details",{key:i,"data-reuse-metric":m.node},
    h("summary",{className:muted+" cursor-pointer"},m.node," · ",m.metric," (",m.unit,") · 数据、划分与样本摘要"),
    h("p",null,"数据 · ",fingerprint("datasetSha256",m.datasetSha256)),
    h("p",null,"划分 · ",fingerprint("splitSha256",m.splitSha256)),
    h("p",null,"样本 · ",fingerprint("sampleSha256",m.sampleSha256)),
    h("p",null,"来源 · ",fingerprint("sourceSha256",m.sourceSha256)));
}

function Evidence({result}) {
  const {cost}=result;
  return h(React.Fragment,null,
    h("p",null,"仅可引用原实验声明的范围，不能证明科学等价或独立复现。"),
    h("p",{className:muted,"data-reuse-cost":"true"},"历史计算 ",cost.computations," 次 · Python 节点回执合计 ",
      cost.historicalMs===null?"耗时未记录":cost.historicalMs+" 毫秒"," · 墙钟耗时未知，未估算节省时间"),
    result.metrics.map(scope),
    h("details",null,h("summary",{className:muted+" cursor-pointer"},"原实验版本与输出 · ",result.outputs.length),
      h("p",null,"实验版本 · ",result.versionId),
      h("p",null,"来源流程修订 · ",fingerprint("sourceWorkflowRevision",result.sourceWorkflowRevision)),
      result.outputs.map(o=>h("p",{key:o.path,"data-reuse-output":o.path},roleName[o.role]," ",o.node," · ",
        o.path," · ",fingerprint("sha256",o.sha256)))));
}

function Citation({text,active}) {
  const area=React.useRef(null);
  const [notice,setNotice]=React.useState("");
  async function copy() {
    if (!active() || !area.current) return;
    area.current.select();
    try {
      await navigator.clipboard.writeText(text);
      setNotice("已复制原实验引用。");
    } catch { setNotice("请在引用框中按 Ctrl+C 复制。"); }
  }
  return h("div",{className:"space-y-1"},
    h("textarea",{ref:area,"aria-label":"核对后的历史引用","data-reuse-reference":"true",
      className:"w-full min-w-0 font-mono text-[11px]",rows:4,readOnly:true,value:text}),
    h("div",{className:row},button("copy","复制历史引用",copy),
      h("span",{role:"status",className:muted},notice || "待审流程未执行，未写入历史结果。")));
}

function assessmentSummary(result) {
  if (result.status==="eligible") return h(Evidence,{result});
  return h("p",{className:muted},result.reasons.map(code=>
    Object.hasOwn(reasons,code)?reasons[code]:"未能核对该条件").join("、") || "请重新检查原实验。");
}

function Assessment({view,busy,context}) {
  const {result,phase,item}=view.state;
  const eligible=result.status==="eligible";
  const files=fileEvidence(result,context.graph);
  const evidence=eligible?result:files && {...files,versionId:result.versionId,metrics:[]};
  return h("div",{className:"min-w-0 space-y-1","data-reuse-assessment":result.status,"data-version-id":result.versionId},
    h("p",{role:"status"},statuses[result.status]),
    assessmentSummary(result),
    phase==="cited"?h(Citation,{text:result.reference,active:view.active}):eligible && button("cite","生成历史引用",view.cite,busy),
    files && h("p",null,"无可比较指标，仅对照输出文件。不能生成历史引用。"),
    evidence && phase!=="citing" && h(ExperimentVariant,{key:result.reviewId || result.versionId,context,
      source:item.workflowId,evidence,active:view.active}));
}

function searchControls(view,busy,locked) {
  const {phase}=view.state;
  return h("div",{className:row},
      button("search",phase==="idle"?"查找重复计算":"重新查找",()=>view.search(0),busy),
      phase!=="idle" && button("close","收起",view.close,locked),
      progress[phase] && h("span",{role:"status",className:muted},progress[phase]));
}

function Preview(props) {
  const view=usePreview(props);
  const {phase,page,result}=view.state;
  const busy=Object.hasOwn(progress,phase) || props.variantBusy;
  const protectedOutputs=props.graph.outputProtection?.blocked===true;
  return h("div",{"data-experiment-reuse":phase,"aria-busy":busy,className:"min-w-0 space-y-1 text-[11px]",
    style:{overflowWrap:"anywhere"}},
    searchControls(view,busy,props.variantBusy),
    phase==="error" && h("p",{role:"alert"},view.state.changed?"原实验证据或流程已变化，请重新核对后再引用。":
      "本次核对未完成，请重新查找。"),
    page && h(Candidates,{view,busy}),
    result && h(Assessment,{view,busy,context:props}),
    h("p",{className:muted},protectedOutputs?"候选仅供核对，副本运行不能自动证明独立复现。":
      "候选仅供核对。请先确认输出路径，另存或备份后从上方原入口审批。重跑可能覆盖原实验文件，不能自动证明独立复现。"));
}
