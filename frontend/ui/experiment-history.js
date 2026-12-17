// Experiment versions stay within one project and conversation. A saved state does not verify current files.
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import * as studio from "./studio-primitives.js";
import {Lineage,VersionImpact,validImpact,validLineage} from "./experiment-lineage.js";

const React=react(),h=React.createElement,Select=studio.StudioSelect || studio.t;
const statuses={verified:"核对通过",changed:"已变更",unverified:"未核实",failed:"失败",incomplete:"未完成"};
const duplicateNote="相同配置候选，不代表独立复现。旧配方指纹不含参数引用关系。";
const parts={input:"输入",output:"输出",environment:"运行环境"};
const rowClass="flex min-w-0 flex-wrap items-center gap-1.5";
const muted="text-[11px] text-muted-foreground";
const text=v=>typeof v==="string" && v.trim().length>0;
const hash=v=>typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const natural=v=>Number.isSafeInteger(v) && v>=0;
const rows=(items,valid)=>Array.isArray(items) && items.every(valid);
const known=v=>Object.hasOwn(statuses,v?.status) && typeof v.reusable==="boolean";
const invalid=()=>Error("实验版本回执不完整或与所选版本不符，请刷新后核对。");
const action=(id,label,run,disabled=false,props={})=>h(Button,{
  size:"sm",variant:"outline",type:"button","data-experiment-action":id,onClick:run,disabled,...props,
},label);

function validRow(row) {
  if (!known(row) || !hash(row.id) || !text(row.workflowId) || !hash(row.workflowRevision)) return false;
  return natural(row.nodeCount) && natural(row.outputCount) && Number.isFinite(Date.parse(row.createdAt))
    && (row.duplicateOf==null || hash(row.duplicateOf));
}

function validPage({items,offset,limit,total}) {
  if (![offset,limit,total].every(natural) || !limit || limit>20 || !rows(items,validRow)) return false;
  return items.length===Math.min(total-offset,limit) && new Set(items.map(i=>i.id)).size===items.length;
}

function validChange(change) {
  if (!text(change?.node) || !Object.hasOwn(parts,change.role)) return false;
  if (change.role==="environment") return change.path==="" && change.status==="changed";
  return text(change.path) && ["missing","changed"].includes(change.status);
}

function validCurrent(value) {
  if (!known(value) || !rows(value.changedNodes,text) || !rows(value.changes,validChange)) return false;
  if (value.status==="verified") return !value.changes.length && !value.changedNodes.length;
  return !value.reusable;
}

function matching(row,selected) {
  return validRow(row) && ["id","workflowId","workflowRevision","nodeCount","outputCount","status","reusable"]
    .every(key=>row[key]===selected[key]);
}

function validMetric(row) {
  if (row?.issue==="limit") return true;
  if (row?.issue==="invalid") return text(row.node);
  return text(row?.metric) && !row.issue && text(row.value);
}

function fileMap(files) {
  return files && typeof files==="object" && !Array.isArray(files) &&
    Object.entries(files).every(([path,sha])=>text(path) && hash(sha));
}

function validNode(node) {
  return text(node?.id) && text(node.tool) && text(node.operationId) && natural(node.attempt)
    && fileMap(node.inputs) && fileMap(node.outputs) && hash(node.argsSha256);
}

function completeNodes({nodes,item}) {
  if (!rows(nodes,validNode) || nodes.length!==item.nodeCount) return false;
  const outputs=nodes.flatMap(n=>Object.keys(n.outputs));
  if (outputs.length!==item.outputCount || new Set(outputs).size!==outputs.length) return false;
  return !item.reusable || (item.status==="verified" && outputs.length>0);
}

function validCheck(result,selected,includeLinks) {
  return matching(result.item,selected) && validCurrent(result.current) && completeNodes(result)
    && rows(result.metrics,validMetric) && validLineage(result,includeLinks);
}

function comparisonRows(result) {
  return rows(result.differences,d=>text(d?.field)) && rows(result.metrics,m=>text(m?.metric))
    && typeof result.duplicate==="boolean" && typeof result.truncated==="boolean";
}

function validCompare(result,left,right) {
  return result.leftId===left.id && result.rightId===right.id
    && validCurrent(result.left) && validCurrent(result.right) && comparisonRows(result) && validImpact(result);
}

function reusable(check) {
  return check?.item.reusable && check.current.reusable;
}

function validReference(result,check) {
  if (result.versionId!==check.item.id || !text(result.reference) || !rows(result.outputs,o=>text(o?.path) && hash(o.sha256))) return false;
  const verified=new Map(check.nodes.flatMap(n=>Object.entries(n.outputs || {})));
  return result.outputs.length===verified.size && result.outputs.every(o=>verified.get(o.path)===o.sha256)
    && new Set(result.outputs.map(o=>o.path)).size===verified.size;
}

function validFork(receipt,versionId,intent) {
  return receipt.versionId===versionId && receipt.intent===intent && receipt.workflowId==="wf_"+intent
    && receipt.status==="ready" && hash(receipt.workflowRevision) && typeof receipt.replayed==="boolean";
}

function versionLabel(row) {
  const title=String(row.label || row.workflowId);
  return title.slice(0,28)+(title.length>28?"…":"")+" · "+row.id.slice(0,10);
}

function Selection({side,row,items,select,disabled}) {
  if (!row) return null;
  const label=side==="left"?"基准":"对照";
  return h("div",{className:"min-w-0 space-y-1",style:{flex:"1 1 13rem"}},
    h("div",{className:"flex min-w-0 items-center gap-1.5"},h("span",{className:muted+" shrink-0"},label),
      h("div",{className:"min-w-0 flex-1"},h(Select,{"aria-label":"实验"+label+"版本",value:row.id,disabled,
        className:"rounded-lg border bg-background px-2 py-0.5 text-[11px]",style:{minWidth:0,maxWidth:"100%"},
        onChange:e=>select(side,items.find(i=>i.id===e.target.value))},
        items.map(i=>h("option",{key:i.id,value:i.id},versionLabel(i)))))),
    h("details",{className:muted},
      h("summary",{className:"cursor-pointer"},"记录时"+statuses[row.status]+" · "+row.nodeCount+" 个节点 · "+row.outputCount+" 个输出"),
      h("p",null,row.label || row.workflowId," · ",row.createdAt),
      h("p",null,"版本 ",row.id),
      h("p",null,"工作流 ",row.workflowId," · ",row.workflowRevision),
      row.reason && h("p",null,row.reason)),
    row.duplicateOf && h("p",{className:muted},duplicateNote," ",row.duplicateOf));
}

function Current({name,value}) {
  return h("div",{className:"space-y-1"},
    h("p",null,name+"当前"+statuses[value.status],value.reason && " · "+value.reason),
    value.changedNodes.length>0 && h("p",{className:muted},"影响节点 ",value.changedNodes.join("、")),
    value.changes.map(({node,role,path,status},i)=>h("p",{key:i,className:muted},
      node," · ",parts[role],status==="missing"?"缺失":"已变更",path && " · "+path)));
}

const fieldNames={inputs:"输入",outputs:"输出",parameters:"参数",runtime:"运行环境",argsSha256:"参数摘要",
  codeSha256:"代码摘要",tool:"工具",node:"节点"};
const scalar=value=>["string","number","boolean"].includes(typeof value)?String(value):"—";
function describeChange(row) {
  const [key,...path]=row.field.split(".");
  const kind=Object.hasOwn(fieldNames,key)?fieldNames[key]:"其他";
  const title=row.node+" · "+kind+(path.length?" "+path.join("."):"");
  return {...row,kind,title};
}

function Digest({row,side,feedback}) {
  const value=row[side],name=side==="before"?"基准":"对照";
  if (!hash(value)) return h("p",{className:muted},name," · ",scalar(value));
  const [notice,setNotice]=feedback;
  const label="复制"+name+" SHA-256 · "+row.title;
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setNotice({label,text:"已复制"+name+"摘要。"});
    } catch { setNotice({label,text:"请选中完整摘要，按 Ctrl+C 复制。"}); }
  }
  return h("div",{className:rowClass},
    h("span",{className:muted},name),
    h("span",{"data-experiment-digest":"true",className:"min-w-0 flex-1 font-mono",
      style:{userSelect:"all",overflowWrap:"anywhere"}},value),
    action("copy-hash","复制",copy,false,{"data-digest-side":side,"aria-label":label}),
    notice?.label===label && h("span",{role:"status",className:muted,style:{flexBasis:"100%"}},notice.text));
}

function Changes({differences}) {
  const feedback=React.useState(null);
  const digests=[],other=[];
  for (const row of differences) {
    const target=hash(row.before) || hash(row.after)?digests:other;
    target.push(describeChange(row));
  }
  const kinds=[...new Set(digests.map(row=>row.kind))];
  return h(React.Fragment,null,
    other.map((row,i)=>h("p",{key:i},row.title," · ",scalar(row.before)," → ",scalar(row.after))),
    digests.length>0 && h("details",{"data-experiment-digests":"true",className:"min-w-0 space-y-1"},
      h("summary",{className:muted+" cursor-pointer"},"SHA-256 差异 · ",digests.length," 项 · ",kinds.join("、")),
      digests.map((row,i)=>h("div",{key:i,"data-experiment-difference":"true",className:"min-w-0 space-y-1"},
        h("p",{"data-experiment-field":"true"},row.title),
        h(Digest,{row,side:"before",feedback}),h(Digest,{row,side:"after",feedback})))));
}

function ComparisonStatus({left,right}) {
  if (left.status==="verified" && right.status==="verified" && left.reason===right.reason)
    return h("p",null,"基准当前核对通过 · 对照当前核对通过",left.reason && " · "+left.reason);
  return h(React.Fragment,null,h(Current,{name:"基准",value:left}),h(Current,{name:"对照",value:right}));
}

function Comparison({result}) {
  return h("div",{"data-experiment-comparison":"true",className:"min-w-0 space-y-1 text-[11px]"},
    h(ComparisonStatus,{left:result.left,right:result.right}),
    result.duplicate && h("p",null,duplicateNote),
    result.truncated && h("p",{role:"status",className:muted},"仅显示部分差异，请分别核对两个版本。"),
    h("p",null,"基准 → 对照 · 差值为对照减基准"),
    !result.metrics.length && h("p",{className:muted},"暂无已记录的指标。"),
    result.metrics.map((m,i)=>h("p",{key:i,"data-experiment-metric":"true"},m.node && m.node+" · ",m.metric," ",m.unit,
      " · ",scalar(m.before)," → ",scalar(m.after),m.delta==null?" · "+(m.reason || "不可比较"):" · 差值 "+scalar(m.delta))),
    h(Changes,{differences:result.differences}),
    result.impact && h(VersionImpact,{impact:result.impact}));
}

function files(kind,paths) {
  return Object.entries(paths || {}).map(([path,sha])=>h("p",{key:kind+path},kind," ",path," · ",hash(sha)?sha:"摘要未核实"));
}

function nodeInfo(node) {
  return h("details",{key:node.id,className:muted},
    h("summary",{className:"cursor-pointer"},node.id," · ",node.tool," · 尝试 ",scalar(node.attempt)),
    h("p",null,"操作 ",scalar(node.operationId)," · 环境 ",scalar(node.runtime?.transport)," ",scalar(node.runtime?.version)),
    hash(node.codeSha256) && h("p",null,"代码摘要 ",node.codeSha256),
    hash(node.argsSha256) && h("p",null,"参数摘要 ",node.argsSha256),
    Object.entries(node.parameters || {}).map(([key,value])=>h("p",{key},key==="seed"?"种子 seed":key," · ",scalar(value))),
    files("输入",node.inputs),files("输出",node.outputs));
}

function metricLabel(m) {
  if (m.issue==="limit") return "指标文件数量超限，部分指标未核实。";
  if (m.issue==="invalid") return "指标文件或回执无效，未核实该指标。";
  return m.metric+" · "+m.value+" "+m.unit;
}

function Verification({check,links,disabled}) {
  return h("div",{"data-experiment-check":check.current.status,className:"space-y-1 text-[11px]"},
    h(Current,{name:"基准",value:check.current}),
    h("p",{className:muted},"核对范围为已记录的依赖和输出，科研结论仍需人工复核。"),
    check.metrics.map((m,i)=>h("p",{key:i},m.node && m.node+" · ",metricLabel(m))),
    check.lineage && h(Lineage,{check,links,disabled}),
    check.nodes.map(nodeInfo));
}

function Reference({result,copy,disabled}) {
  const ref=React.useRef(null);
  return h("div",{className:"space-y-1"},
    h("textarea",{ref,rows:4,readOnly:true,"aria-label":"可追溯的实验引用","data-experiment-reference":"true",
      value:result.reference,className:"w-full min-w-0 font-mono text-[11px]"}),
    h("div",{className:rowClass},action("copy","复制引用",()=>copy(ref.current),disabled),
      h("span",{className:muted},"仅引用记录与输出，不执行计算。")),
    h("details",{className:muted},h("summary",{className:"cursor-pointer"},"引用的输出 · "+result.outputs.length),
      result.outputs.map(item=>h("p",{key:item.path},item.path," · ",item.sha256))));
}

function sourceReady(workflow,graph,chat) {
  if (!workflow || !graph || graph.workflowId!==workflow.id || !hash(graph.workflowRevision)) return false;
  return (!workflow.chatId || workflow.chatId===chat) && workflow.workflowRevision===graph.workflowRevision;
}

function remember(store,scope) {
  if (store.experiments?.scope===scope) return store.experiments;
  return {scope,labels:new Map(),intents:new Map(),offset:0};
}

function pageSelection(page,memory,saved) {
  const left=saved || memory.left || page.items[0];
  const right=saved ? memory.left : memory.right;
  return {page,left,right:right && right.id!==left?.id ? right : page.items.find(row=>row.id!==left?.id)};
}

function uniqueOptions({page,left,right}) {
  const options=new Map(page.items.map(row=>[row.id,row]));
  for (const row of [left,right]) if (row) options.set(row.id,row);
  return Array.from(options.values());
}

function VersionPicker({data,disabled,select,load}) {
  const {page,left,right}=data;
  if (!page) return null;
  const {total,offset,limit}=page;
  if (!total) return h("p",{className:muted},"暂无实验版本。选择工作流后记录当前版本。");
  const items=uniqueOptions(data);
  return h(React.Fragment,null,
    total>limit && h("div",{className:rowClass},
      h("span",{className:muted},(offset+1)+"–"+(offset+page.items.length)+" / "+total+" · 翻页保留已选版本"),
      action("previous","上一页",()=>load(Math.max(0,offset-limit)),disabled || offset===0),
      action("next","下一页",()=>load(offset+limit),disabled || offset+limit>=total)),
    h("div",{className:"flex min-w-0 flex-wrap items-start gap-2"},
      h(Selection,{row:left,side:"left",items,disabled,select}),
      h(Selection,{row:right,side:"right",items,disabled,select})));
}

const progress={list:"正在读取实验版本…",record:"正在记录版本…",check:"正在核对当前文件…",
  links:"正在重新核对文件与关联成果…",
  compare:"正在比较版本…",reuse:"正在重新核对输出…",fork:"正在新建待审工作流…",copy:"正在复制…"};

function createNotice(receipt) {
  return (receipt.replayed?"已找回":"已新建")+"待审工作流 "+receipt.workflowId+"，未执行。";
}

function newDraft(receipt,workflow) {
  return receipt && receipt.workflowId===workflow?.id && receipt.workflowRevision===workflow.workflowRevision
    && workflow.status==="ready";
}

function RecordForm({workflow,ready,label,change,record,disabled}) {
  if (!workflow) return h("p",{className:muted},"请先创建工作流，或查看本会话已有记录。");
  return h("div",{className:rowClass},
    h("input",{"aria-label":"实验版本说明",placeholder:"版本说明（选填，最多 80 字）",value:label,maxLength:80,
      disabled,onInput:e=>change(e.target.value),className:"min-w-0 flex-1 text-xs"}),
    action("record","记录当前版本",record,disabled || !ready),
    !ready && h("span",{className:muted},"请先核对当前会话的工作流与版本。"));
}

function HistoryActions({data,enabled,writable,disabled,verify,compare,reuse,create}) {
  if (!data.left || !data.page?.total) return null;
  const canCreate=enabled && writable;
  return h("div",{className:rowClass},
    action("verify","核对基准版本",verify,disabled),
    data.right && action("compare","比较版本",compare,disabled),
    enabled && action("reuse","复用为引用",reuse,disabled),
    canCreate && action("create","新建待审工作流",create,disabled),
    canCreate && h("span",{className:muted},"只建副本，不自动运行。"));
}

export function ExperimentHistory(props) {
  const {project,session,writable,workflow}=props;
  if (!project?.id || !session?.id) return null;
  const write=writable && project.role!=="reader";
  const scope=JSON.stringify([project.id,session.id,project.role,project.generation,session.toolEventStream?.generation,write]);
  return h(HistoryView,{...props,key:JSON.stringify([scope,workflow?.id,workflow?.workflowRevision]),scope,writable:write});
}

function useHistoryState({store,scope,workflow,graph,session,blocked}) {
  const memory=React.useMemo(()=>remember(store,scope),[store,scope]);
  const id=workflow?.id;
  const [label,setLabel]=React.useState(()=>memory.labels.get(id) || "");
  const [data,setData]=React.useState(null);
  const pending=React.useRef(null);
  const rendered=React.useRef(null);
  const marker={};
  rendered.current=marker;
  React.useLayoutEffect(()=>{
    store.experiments=memory;
    return ()=>{pending.current=null;rendered.current=null;};
  },[memory]);
  function change(value) {
    memory.labels.set(id,value);
    setLabel(value);
  }
  const active=()=>rendered.current===marker && !pending.current;
  const ready=sourceReady(workflow,graph,session.id);
  const disabled=Boolean(data?.busy || blocked);
  return {memory,id,label,change,data,setData,active,pending,ready,disabled};
}

async function call({request,project,session},kind,args) {
  const result=await request("lab-resources",{project:project.id,op:"r18-front",
    args:{action:"workflow-experiment-"+kind,chat:session.id,...args}});
  if (result?.ok!==true) throw invalid();
  return result;
}

// Only the open view and its most recent request may publish a reply.
async function run({active,pending,setData},kind,work,base={}) {
  if (!active()) return;
  const ticket={};
  pending.current=ticket;
  const current=()=>pending.current===ticket;
  setData({...base,busy:kind});
  try {
    const patch=await work(current);
    if (current()) setData({...base,...patch});
  } catch (err) {
    if (current()) setData({...base,check:null,error:err?.message || "操作未完成，请重新核对。"});
  } finally {
    if (current()) pending.current=null;
  }
}

async function readPage(view,offset,current,saved) {
  const page=await call(view,"list",{offset});
  if (!validPage(page)) throw invalid();
  const selected=pageSelection(page,view.memory,saved);
  if (current()) Object.assign(view.memory,{offset:page.offset,left:selected.left,right:selected.right});
  return selected;
}

const writing=data=>["record","fork"].includes(data.busy);
function closeHistory({data,pending,setData}) {
  if (writing(data)) return;
  pending.current=null;
  setData(null);
}

function selectVersion({active,data,memory,setData},side,row) {
  if (!active() || !row) return;
  const other=side==="left"?"right":"left";
  memory[other]=data[other]?.id===row.id ? data[side] : data[other];
  memory[side]=row;
  setData({page:data.page,left:memory.left,right:memory.right});
}

async function recordVersion(view,current) {
  const {id,graph,label,change}=view;
  const result=await call(view,"record",{workflowId:id,workflowRevision:graph.workflowRevision,label:label.trim()});
  if (!validRow(result.item) || result.item.workflowId!==id || result.item.workflowRevision!==graph.workflowRevision
      || typeof result.existing!=="boolean") throw invalid();
  if (!current()) return;
  change("");
  const page=await readPage(view,0,current,result.item);
  return {...page,notice:result.existing?"已有记录，未重复写入。":"已记录实验版本。"};
}

function acceptDraft({session,memory},current,result,row) {
  if (!current() || row?.workflowRevision!==result.workflowRevision || row.status!=="ready") return false;
  if (row.chatId && row.chatId!==session.id) return false;
  memory.created=result;
  memory.intents.delete(result.versionId);
  return true;
}

async function createDraft(view,current) {
  const {data,memory,loadList}=view;
  const versionId=data.left.id;
  const intent=memory.intents.get(versionId) || crypto.randomUUID().replaceAll("-","");
  memory.intents.set(versionId,intent);
  const result=await call(view,"fork",{versionId,intent});
  if (!current()) return;
  if (!validFork(result,versionId,intent)) throw invalid();
  const target=await loadList(result.workflowId,row=>acceptDraft(view,current,result,row));
  if (!target) throw Error("新工作流尚未在清单中核实。请核对后重试，勿重复创建。");
  return {notice:createNotice(result)};
}

async function verifyVersion(view,includeLinks=false) {
  const {left}=view.data;
  const args={versionId:left.id};
  if (includeLinks) args.includeLinks=true;
  const check=await call(view,"check",args);
  if (!validCheck(check,left,includeLinks)) throw invalid();
  return {check};
}

async function compareVersions(view) {
  const {left,right}=view.data;
  const result=await call(view,"compare",{leftId:left.id,rightId:right.id});
  if (!validCompare(result,left,right)) throw invalid();
  return {comparison:result};
}

async function reuseReference(view) {
  const {left,check}=view.data;
  const result=await call(view,"reuse",{versionId:left.id});
  if (!validReference(result,check)) throw invalid();
  return {reference:result};
}

async function copyReference(reference) {
  try {
    await navigator.clipboard.writeText(reference.reference);
    return {notice:"已复制实验引用。"};
  } catch { return {notice:"请在引用框中按 Ctrl+C 复制。"}; }
}

function copySelection(view,selection,input) {
  const {check,reference}=view.data;
  input?.select?.();
  return run(view,"copy",()=>copyReference(reference),{...selection,check,reference});
}

function commands(view) {
  const {data,blocked,ready,writable}=view;
  const {page,left,right,check}=data;
  const selection={page,left,right};
  const reusableNow=reusable(check) && !blocked;
  return {
    record:()=>writable && ready && !blocked && run(view,"record",current=>recordVersion(view,current),selection),
    verify:()=>run(view,"check",()=>verifyVersion(view),selection),
    links:()=>!view.disabled && run(view,"links",()=>verifyVersion(view,true),{...selection,check}),
    compare:()=>run(view,"compare",()=>compareVersions(view),selection),
    reuse:()=>reusableNow && run(view,"reuse",()=>reuseReference(view),{...selection,check}),
    create:()=>writable && reusableNow && run(view,"fork",current=>createDraft(view,current),selection),
    copy:input=>copySelection(view,selection,input),
  };
}

function heading(view,load,record) {
  const {data,disabled,writable,workflow,ready,label,change}=view;
  return h(React.Fragment,null,
    h("div",{className:rowClass},
      action("close","收起实验版本",()=>closeHistory(view),writing(data),{"aria-expanded":true}),
      action("refresh","刷新版本",()=>load(0),disabled),
      h("span",{className:muted},"本会话 · ",writable?"可记录":"只读"," · 复用前须重新核对文件")),
    writable && h(RecordForm,{workflow,ready,label,change,record,disabled}),
    data.busy && h("p",{role:"status",className:muted},progress[data.busy]),
    data.error && h("p",{role:"alert",className:"text-destructive"},data.error),
    data.notice && h("p",{role:"status",className:muted},data.notice));
}

function HistoryView(props) {
  const view={...props,...useHistoryState(props)};
  const {memory,workflow,data,disabled,writable}=view;
  const load=offset=>run(view,"list",current=>readPage(view,offset,current));
  if (!data) return h("div",{className:rowClass},
    action("open","实验版本",()=>load(memory.offset),false,{"aria-expanded":false}),
    newDraft(memory.created,workflow) && h("span",{role:"status",className:muted},createNotice(memory.created)));
  const {verify,compare,reuse,create,record,copy,links}=commands(view);
  const select=(side,row)=>selectVersion(view,side,row);
  return h("section",{"aria-label":"实验版本","data-experiment-history":"true","aria-busy":!!data.busy,
    className:"min-w-0 space-y-2 border-t pt-2",style:{overflowWrap:"anywhere"}},
    heading(view,load,record),
    h(VersionPicker,{data,disabled,select,load}),
    h(HistoryActions,{data,enabled:reusable(data.check),writable,disabled,verify,compare,reuse,create}),
    data.comparison && h(Comparison,{result:data.comparison}),
    data.check && h(Verification,{check:data.check,links,disabled}),
    data.reference && h(Reference,{result:data.reference,copy,disabled}));
}
