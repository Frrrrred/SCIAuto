// A user-initiated, bounded inspection of completed workflows in this conversation.
import { ResearchRevision } from "./research-revision.js";
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { ClaimComparison, readTopology, currentEvidence, reviewNodes } from "./sciauto-dag-workflow.js";

const React=react(),h=React.createElement, PAGE=5;
const sha=s=>typeof s==="string" && /^[a-f0-9]{64}$/.test(s);
const task=(title,click,disabled=false,primary=false)=>h(Button,{type:"button",size:"sm",
  variant:primary?"default":"outline",onClick:click,disabled},title);
const paperName=doc=>(doc.kind==="typ"?"Typst":"LaTeX")+" v"+doc.rev;
const muted="text-muted-foreground";
const caption="flex flex-wrap items-center gap-2";
const words=arr=>Array.isArray(arr) && arr.every(v=>typeof v==="string" && v.length);
const positive=v=>Number.isSafeInteger(v) && v>0;
const validId=id=>typeof id==="string" && /^[a-f0-9]{32}$/.test(id);

function correctionMatches(c) {
  return c.corrected===undefined || (c.corrected===true && c.literal===c.after &&
    words([c.original]) && c.original!==c.literal);
}

function validClaim(c) {
  const inputs=c.inputs;
  return correctionMatches(c) && [c.figureId,c.versionId,c.resultId].every(validId) && sha(c.dataSha256) &&
    words([c.file,c.metric,c.literal,c.after,c.path]) && [c.line,c.column].every(positive) &&
    inputs && typeof inputs==="object" && !Array.isArray(inputs) && Object.values(inputs).every(sha);
}

function validCoverage(summary) {
  return summary===undefined || (Number.isSafeInteger(summary?.unlinked) && summary.unlinked>=0 &&
    typeof summary.partial==="boolean");
}

function validDoc(doc,ids) {
  return validCoverage(doc.numericReview) && ["tex","typ"].includes(doc.kind) && positive(doc.rev) && doc.attachments.length>0 &&
    doc.attachments.every(a=>words([a.name,a.version]) && ids.has(a.id)) &&
    doc.bibliography.every(b=>words([b.name]));
}

function validSteps(data,graph) {
  const ids=new Set(graph.nodes.map(n=>n.id));
  return ids.size>0 && data.steps.every(s=>ids.delete(s.node) && words(s.inputs) && words(s.outputs)) &&
    ids.size===0 && data.changes.every(c=>words([c.path,c.node]) && data.changedNodes.includes(c.node));
}

function declaredFigure(figure,steps) {
  const {node,path,id,version,role,affected,declaredPath=path}=figure;
  const step=steps.get(node);
  if (!step || !words([path,version,node,id]) || typeof affected!=="boolean") return false;
  if (role==="input") return step.inputs.includes(declaredPath);
  return role==="output" && step.outputs.includes(declaredPath);
}

function linksClaim(doc,plots,claim) {
  const plot=plots.get(claim.figureId);
  return doc.kind===claim.kind && doc.rev===claim.rev && plot?.role==="output" &&
    plot.path===claim.path && doc.attachments.some(a=>a.id===claim.figureId);
}

function validLinks(data) {
  const plots=new Map(data.figures.map(f=>[f.id,f]));
  const steps=new Map(data.steps.map(s=>[s.node,s]));
  return plots.size===data.figures.length && data.figures.every(f=>declaredFigure(f,steps)) &&
    data.manuscripts.every(doc=>validDoc(doc,plots)) &&
    data.bindings.every(c=>validClaim(c) && data.manuscripts.some(doc=>linksClaim(doc,plots,c)));
}

function matches(doc) {
  const counts=new Map();
  for (const a of doc.attachments) counts.set(a.name,(counts.get(a.name)||0)+1);
  return counts;
}

function needsReview(doc,plots) {
  return doc.numericReview?.unlinked>0 || doc.numericReview?.partial ||
    matches(doc).size<doc.attachments.length ||
    doc.attachments.some(a=>a.ambiguous || plots.get(a.id).affected || plots.get(a.id).version!==a.version) ||
    doc.bibliography.some(b=>b.rev && b.rev!==b.latest);
}

function reviewReasons(impact) {
  const {figures,manuscripts,pendingNodes,bindings}=impact;
  const plots=new Map(figures.map(f=>[f.id,f]));
  const affected=figures.filter(f=>f.affected);
  const papers=manuscripts.filter(doc=>needsReview(doc,plots));
  const parts=[];
  if (pendingNodes.length) parts.push(pendingNodes.length+" 个步骤");
  if (affected.length) parts.push(affected.length+" 张图");
  if (papers.length) parts.push(papers.length+" 份稿件");
  const pending=bindings.filter(c=>!c.corrected);
  if (pending.length) parts.push(pending.length+" 处数值差异");
  if (impact.partial) parts.push("部分来源未核实");
  return parts;
}

function inspection(flow,graph) {
  const evidence=currentEvidence(graph,flow.id,flow.workflowRevision);
  if(evidence?.status==="unverified" && evidence.dependencyNotice)
    return {flow,attention:true,status:"待复核 · "+evidence.dependencyNotice};
  const data=graph.impact;
  if (!reviewNodes(evidence,data) || typeof data.partial!=="boolean" ||
      !validSteps(data,graph) || !validLinks(data)) throw Error("未取得同一次核对的完整记录");
  const reasons=reviewReasons(data);
  if (graph.lastVersion?.status==="pending") reasons.unshift("写入中断，请先恢复");
  const status=reasons.length?"待复核 · "+reasons.join("、"):
    evidence.status==="changed"?"已采用成果已核验，未发现新变化":"未发现新变化";
  return {flow,data,status,attention:reasons.length>0};
}

function unresolved(flow) {
  return {flow,attention:true,retryable:sha(flow.workflowRevision),status:"无法核对，请刷新清单或在原流程检查执行记录。"};
}

function checked(flow,graph) {
  if (graph?.ok===false) return unresolved(flow);
  try { return inspection(flow,graph); }
  catch { return unresolved(flow); }
}

async function inspect(props,flow) {
  const {request,project,session}=props;
  if (!sha(flow.workflowRevision)) return unresolved(flow);
  try {
    const graph=await readTopology(request,project,session,flow.id,
      {workflowRevision:flow.workflowRevision,verifyFiles:true,includeImpact:true,resultsOnly:true});
    return checked(flow,graph);
  } catch {
    return unresolved(flow);
  }
}

async function inspectBatch({request,project,session},page) {
  const flows=page.map(f=>({workflowId:f.id,workflowRevision:f.workflowRevision}));
  try {
    const response=await request("lab-resources",{project:project.id,op:"r18-front",
      args:{action:"workflow-results-batch",chat:session.id,flows}});
    const rows=response?.results;
    if (response?.ok===false || !Array.isArray(rows) || rows.length!==flows.length)
      return page.map(unresolved);
    return page.map((flow,i)=>checked(flow,rows[i]));
  } catch {
    // Do not retry individual rows after a batch conflict.
    return page.map(unresolved);
  }
}

async function inspectPage(props,page,limit,publish) {
  if (page.length>1 && page.length<=limit && page.every(f=>sha(f.workflowRevision))) {
    publish(await inspectBatch(props,page));
    return;
  }
  const results=[];
  for (const flow of page) {
    results.push(await inspect(props,flow));
    if (!publish([...results])) return;
  }
}

function useResults(props) {
  const {project,session,request,writable}=props;
  const [state,put]=React.useState({rows:[],offset:0,results:[],loading:true});
  const generation=React.useRef(0),locked=React.useRef(false);
  async function list() {
    const tag=++generation.current;
    locked.current=false;
    put({rows:[],offset:0,results:[],loading:true});
    try {
      const response=await request("lab-resources",{project:project.id,op:"r18-front",
        args:{action:"workflows-list",chat:session.id,...(writable && {includeSemanticSlot:true})}});
      if (response.ok===false) throw Error();
      const rows=response.workflows.filter(f=>f.chatId===session.id && f.status==="complete");
      const limit=Number.isSafeInteger(response.resultsBatchLimit)?response.resultsBatchLimit:0;
      const slot=writable && validId(response.semanticSlotId)?response.semanticSlotId:null;
      if (tag===generation.current) put({rows,offset:0,results:[],limit,slot,listId:tag});
    } catch {
      if (tag===generation.current) put({rows:[],offset:0,results:[],error:"读取流程清单失败，请重试。"});
    }
  }
  React.useLayoutEffect(()=>{
    list();
    return ()=>{++generation.current;};
  },[project.id,session.id,request,writable]);
  const seen=generation.current;
  async function forget() {
    if (!writable || !state.slot || locked.current || seen!==generation.current) return;
    const tag=++generation.current;
    locked.current=true;
    put(prev=>({...prev,clearance:"pending"}));
    try {
      const reply=await request("lab-resources",{project:project.id,op:"r18-front",args:{
        action:"workflow-forget-semantic-checkpoint",chat:session.id,expectedId:state.slot,confirmed:true}});
      if (reply?.ok!==true || reply.forgottenId!==state.slot) throw Error();
      if (tag===generation.current) put(prev=>({...prev,slot:null,clearance:"forgotten"}));
    } catch {
      if (tag===generation.current) put(prev=>({...prev,slot:null,clearance:"uncertain"}));
    } finally {if (tag===generation.current) locked.current=false;}
  }
  const page=state.rows.slice(state.offset,state.offset+PAGE);
  async function check(retry=false) {
    if (locked.current) return;
    const targets=retry?state.results.filter(r=>r.retryable).map(r=>r.flow):page;
    if (!targets.length) return;
    const tag=++generation.current;
    locked.current=true;
    put({...state,results:retry?state.results:[],busy:true,paths:retry?state.paths:new Map(),detail:null});
    try {
      await inspectPage(props,targets,state.limit,results=>{
        if (tag!==generation.current) return false;
        const updated=new Map(results.map(r=>[r.flow,r]));
        put(prev=>({...prev,results:retry?prev.results.map(r=>updated.get(r.flow)||r):results,
          busy:results.length<targets.length}));
        return true;
      });
    } finally {if (tag===generation.current) locked.current=false;}
  }
  function move(delta) {
    if (!locked.current) put({...state,results:[],paths:null,offset:state.offset+delta*PAGE});
  }
  function choose(data,path) {
    put(prev=>({...prev,paths:new Map(prev.paths).set(data,path)}));
  }
  const select=detail=>put(prev=>({...prev,detail}));
  return {...state,page,check,list:()=>!locked.current && list(),move,choose,select,forget};
}

function position(claim) {
  return claim.file+" · "+claim.line+" 行 "+claim.column+" 列";
}

function Claim({claim,show}) {
  return h("div",{className:"space-y-1 border-l-2 pl-3"},
    h("strong",null,position(claim)+(claim.corrected?" · 已修订":"")),
    h("p",null,claim.metric+"　稿中 "+claim.literal+" · 采用时 "+claim.after),
    h("p",{className:muted,title:claim.dataSha256},"图 "+claim.figureId.slice(0,8)+" ← "+claim.path),
    Object.entries(claim.inputs).map(([path,hash])=>h("p",{key:path,title:hash},"输入 "+path+" · "+hash.slice(0,12))),
    task("查看数值来源",()=>show(claim)));
}

function NumericStatus({summary,revise,claims}) {
  return h("div",{className:"space-y-1"},
    summary?.unlinked>0 && h("p",{className:muted},summary.unlinked+
      " 处候选数字未关联，请在原稿中核对其含义。未关联数字不会自动修改。"),
    summary?.partial && h("p",{role:"status"},"仅核对了部分数字，请检查完整稿件。"),
    revise && claims.length>0 && task("修订论文数值",()=>revise(claims[0])));
}

function attachmentVersion(a,plot,counts) {
  return (plot.version!==a.version?" · 历史图版 ":" · 当前图版 ")+a.version.slice(0,8)+
    (a.ambiguous || counts.get(a.name)>1?" · 多个匹配，需核对来源":"");
}

function Pages({items,label,render}) {
  const [offset,move]=React.useState(0);
  const size=25,start=offset<items.length?offset:0,end=Math.min(start+size,items.length);
  return h("div",{className:"space-y-1"},items.slice(start,end).map(render),
    items.length>size && h("div",{className:caption},
      task("上一页"+label,()=>move(start-size),start===0),
      h("span",{role:"status"},label+" "+(start+1)+"–"+end+" / "+items.length),
      task("下一页"+label,()=>move(end),end===items.length)));
}

function Document({doc,figures,bindings,show,revise}) {
  const plots=new Map(figures.map(f=>[f.id,f]));
  const counts=matches(doc);
  const attachments=doc.attachments.filter(a=>plots.has(a.id));
  if (!attachments.length) return null;
  const claims=bindings.filter(c=>linksClaim(doc,plots,c));
  return h("section",{className:"space-y-1.5 border-t pt-2"},
    h("strong",null,paperName(doc)+" · "+claims.length+" 处人工关联"),
    h(Pages,{items:attachments,label:"附件",render:(a,i)=>h("p",{key:i},a.name+" ← 图 "+a.id.slice(0,8)+
      attachmentVersion(a,plots.get(a.id),counts)+" ← "+plots.get(a.id).path+
      (plots.get(a.id).affected?" · 待复核":""))}),
    doc.bibliography.map(b=>b.rev && b.rev!==b.latest && h("p",{key:b.name},b.name+" · 文献库已更新至 v"+b.latest)),
    claims.map((claim,i)=>h(Claim,{key:i,claim,show})),
    h(NumericStatus,{summary:doc.numericReview,claims,revise}));
}

function descendants(steps,path) {
  const consumers=new Map(),linked=new Map(),files=new Set([path]);
  for (const step of steps) {
    // Selecting one output identifies its producer, without selecting its siblings.
    if (step.outputs.includes(path)) linked.set(step.node,{node:step.node,inputs:[],outputs:[path]});
    for (const input of step.inputs) {
      if (!consumers.has(input)) consumers.set(input,[]);
      consumers.get(input).push(step);
    }
  }
  // Set iteration includes newly discovered files. Expand each step only once.
  for (const input of files) {
    for (const step of consumers.get(input) || []) {
      if (linked.has(step.node)) continue;
      linked.set(step.node,step);
      for (const output of step.outputs) files.add(output);
    }
  }
  return {files,linked};
}

function traceResults(data,path) {
  if (!path) return data;
  const {files,linked}=descendants(data.steps,path);
  const figures=data.figures.filter(f=>{
    const name=f.declaredPath || f.path;
    return files.has(name) && (f.role==="input" || linked.get(f.node)?.outputs.includes(name));
  });
  const ids=new Set(figures.map(f=>f.id));
  const manuscripts=data.manuscripts.filter(doc=>doc.attachments.some(a=>ids.has(a.id)));
  return {files,steps:[...linked.values()],figures,manuscripts};
}

function TraceSteps({data,trace}) {
  const direct=new Set(data.changes.map(c=>c.node));
  const pending=new Set(data.pendingNodes),changed=new Set(data.changedNodes);
  function status(node) {
    if (pending.has(node)) return direct.has(node)?"原记录已失效":"待运行（需先确认）";
    if (data.partial) return "证据不全";
    return changed.has(node)?"已采用新结果":"未发现变化";
  }
  return trace.steps.map(({node,inputs,outputs})=>{
    const paths=inputs.filter(p=>trace.files.has(p));
    const chain=[paths.join("、"),node,outputs.join("、")].filter(Boolean);
    return h("p",{key:node},chain.join(" → "),h("span",{className:pending.has(node)?"text-destructive":muted}," · "+status(node)));
  });
}

function TraceFigures({trace}) {
  const links=new Map(trace.figures.map(plot=>[plot.id,{plot,labels:[]}]));
  for (const doc of trace.manuscripts) {
    const counts=matches(doc);
    for (const a of doc.attachments) {
      const link=links.get(a.id);
      if (link) link.labels.push(paperName(doc)+" · "+a.name+attachmentVersion(a,link.plot,counts));
    }
  }
  return h(Pages,{items:[...links.values()],label:"引用",render:({plot,labels})=>h("p",{key:plot.id},
    [plot.declaredPath || plot.path,"图 "+plot.id.slice(0,8),labels.join("、")].filter(Boolean).join(" → "))});
}

function Trace({data,trace}) {
  const [expanded,toggle]=React.useState(false);
  return h("div",{className:"space-y-1"},
    h("div",{className:caption},
      h("strong",null,"关联 "+trace.steps.length+" 个步骤 · "+trace.figures.length+" 张图 · "+trace.manuscripts.length+" 份稿件"),
      h(Button,{type:"button",size:"sm",variant:"outline","aria-expanded":expanded,
        onClick:()=>toggle(!expanded)},expanded?"收起引用链":"展开引用链")),
    h("p",{className:muted},"按声明的文件路径追踪下游，点击同一文件可取消筛选。"),
    data.partial && h("p",{role:"status"},"证据不全，计数仅包括已找到的关联。"),
    expanded && h("div",{role:"region","aria-label":"声明引用链",className:"max-h-56 space-y-1 overflow-auto break-all border-l-2 pl-3"},
      h(TraceSteps,{data,trace}),h(TraceFigures,{trace})));
}

function DataView({data,show,revise,selected="",choose}) {
  const paths=[...new Set(data.steps.flatMap(s=>[...s.inputs,...s.outputs]))];
  const trace=React.useMemo(()=>traceResults(data,selected),[data,selected]);
  const {figures,manuscripts}=trace;
  return h("div",{className:"space-y-2"},
    h("div",{className:caption},
      h("span",{className:muted},"数据文件"),
      h("div",{className:"flex flex-wrap gap-1 max-h-40 overflow-auto"},
        paths.map(path=>h(Button,{key:path,type:"button",size:"sm","aria-pressed":selected===path,
          variant:selected===path?"default":"outline",onClick:()=>choose(selected===path?"":path),
          style:{maxWidth:"100%",whiteSpace:"normal",overflowWrap:"anywhere"}},path)))),
    selected && h(Trace,{key:selected,data,trace}),
    h(Pages,{key:selected,items:figures,label:"图件",
      render:f=>h("p",{key:f.id},f.path+" → 图 "+f.id.slice(0,8)+(f.affected?" · 待复核":""))}),
    !figures.length && h("p",{className:muted},"未匹配到关联图件。"),
    manuscripts.map(doc=>h(Document,{key:doc.kind+":"+selected,doc,figures,bindings:data.bindings,show,revise})));
}

function Row({entry,papers,open,show,revise,selected,choose}) {
  const {flow,data,status,attention}=entry;
  const scan=data?.attachmentScan;
  return h("article",{className:"sciauto-rail-card space-y-2 text-xs break-words"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("strong",{className:"text-sm"},flow.objective || flow.id),task("打开流程",()=>open(flow.id))),
    h("p",{className:attention?"text-destructive":muted},status),
    data && h("p",{className:muted},flow.id+" · "+new Date(data.checkedAt).toLocaleString("zh-CN")+
      " · "+data.figures.length+" 张图 · "+data.manuscripts.length+" 份已保存稿件"),
    scan?.total>0 && h("p",{className:muted},"已核对图件版本 "+scan.checked+" / "+scan.total+" · "+scan.batches+" 批"+
      (scan.checked<scan.total?" · 待核对 "+(scan.total-scan.checked):"")),
    data?.changes.map((item,i)=>h("p",{key:i},item.path+
      (item.status==="missing"?" 缺失":" 与原始执行记录不同")+" · "+item.node)),
    data && (papers ? (data.manuscripts.length?data.manuscripts.map(doc=>
      h(Document,{key:doc.kind,doc,figures:data.figures,bindings:data.bindings,show,revise})):
      h("p",{className:muted},data.partial?"核对未完成，尚不能排除附件关联。":"未匹配到已保存的稿件附件。")):h(DataView,{data,show,revise,selected,choose})));
}

function Controls({state}) {
  const {rows,page,offset,busy,loading,check,list,move}=state;
  const locked=busy || state.clearance==="pending";
  const end=offset+page.length;
  return h("div",{className:caption},
    h("strong",{className:"text-sm"},"本会话已完成的流程 · "+rows.length),
    page.length>0 && task(busy?"核对中…":"核对本页成果",()=>check(),locked,true),
    state.results.some(r=>r.retryable) && task("仅重试未完成项",()=>check(true),locked),
    task("刷新清单",list,locked || loading),
    rows.length>PAGE && h("span",null,(offset+1)+"–"+end+" / "+rows.length),
    offset>0 && task("上一页",()=>move(-1),locked),
    end<rows.length && task("下一页",()=>move(1),locked));
}

function ClearRecord({state}) {
  const [confirm,ask]=React.useState(false);
  if (state.clearance==="pending") return h("p",{role:"status"},"正在清除本地核对记录…");
  if (state.clearance==="forgotten") return h("p",{role:"status"},"本地核对记录已清除。");
  if (state.clearance==="uncertain") return h("p",{role:"alert"},"未能确认清除结果，请刷新清单。");
  if (!state.slot) return null;
  if (!confirm) return task("清除本地核对记录",()=>ask(true),state.busy);
  return h("div",{className:caption},
    h("span",null,"清除本账户在本工程的唯一一份本地核对记录？不影响数据原件，操作不可撤销。"),
    task("确认清除记录",state.forget,state.busy),task("取消清除",()=>ask(false)));
}

function Unchecked({state,open}) {
  if (state.error) return h("p",{role:"alert"},state.error);
  if (state.loading) return h("p",{role:"status"},"正在读取清单…");
  if (!state.page.length) return h("p",null,"当前会话没有已完成的流程。");
  if (state.busy) return h("p",{role:"status"},"正在核对文件和已保存稿件…");
  return state.page.map(flow=>h(Row,{key:flow.id,entry:{flow,status:"尚未核对"},open}));
}

function Detail({detail,props,back,saved}) {
  const {claim,flow}=detail;
  const scope={chat:props.session.id,workflowId:flow.id,workflowRevision:flow.workflowRevision};
  async function call(args) {
    const reply=await props.request("lab-resources",{project:props.project.id,op:"r18-front",args});
    if (reply?.ok===false) throw Error(reply.message || "本次请求未完成，请返回科研成果重新核对。");
    return reply;
  }
  const read=(action,args)=>call({...args,...scope,action});
  if (!detail.revise) return h(ClaimComparison,{scope,claim,read,downloads:props.downloads,back});
  if (!props.writable) return task("返回科研成果",back);
  const {kind,rev,versionId,resultId}=claim;
  const doc={...scope,kind,rev,versionId,resultId};
  const renderPage=(pdfBase64,firstPage)=>call({action:"render-pdf-pages",pdfBase64,firstPage,maxPages:1,dpi:120});
  return h(ResearchRevision,{doc,read,renderPage,downloads:props.downloads,back,saved});
}

function DisplayOptions({state,papers,byPaper,pending,filter,empty}) {
  return h("div",{className:caption},
    task(papers?"按数据查看":"按论文查看",()=>byPaper(!papers)),
    task(pending?"显示全部":"仅看待处理",()=>filter(!pending)),
    h("span",{role:"status"},"本页已核对 "+state.results.length+" 个，待处理 "+state.results.filter(x=>x.attention).length+" 个"),
    empty && !state.busy && h("p",null,"已核对的流程中没有待处理项。"));
}

function Overview(props) {
  const state=useResults(props);
  const [papers,byPaper]=React.useState(false),[pending,filter]=React.useState(false);
  const {detail,select}=state;
  const [notice,notify]=React.useState("");
  const shown=state.results.filter(entry=>!pending || entry.attention);
  function saved(receipt) {
    notify("已另存 "+paperName(receipt)+"，原稿保留在历史版本中。");
    select(null);
    filter(false);
    state.check();
  }
  if (detail) return h(Detail,{detail,props,back:()=>select(null),saved});
  const editable=props.writable && !state.busy;
  return h("section",{"aria-label":"科研成果",className:"space-y-3 text-xs"},
    h(Controls,{state}),
    props.writable && h(ClearRecord,{key:state.listId,state}),
    notice && h("p",{role:"status"},notice),
    h("p",{className:muted},"核对会读取本页最多 5 个流程的文件与已保存稿件，不执行脚本。数值关联仅表示已人工选择来源，正文差异需单独复核。"),
    !state.results.length && h(Unchecked,{state,open:props.open}),
    state.results.length>0 && h(DisplayOptions,{state,papers,byPaper,pending,filter,empty:!shown.length}),
    shown.map(entry=>h(ResultRow,{key:entry.flow.id,entry,papers,open:props.open,editable,state})));
}

function ResultRow({entry,papers,open,editable,state}) {
  const {select,paths}=state;
  const show=claim=>select({claim,flow:entry.flow});
  const revise=editable ? claim=>select({claim,flow:entry.flow,revise:true}) : null;
  return h(Row,{entry,papers,open,show,revise,selected:paths.get(entry.data),choose:path=>state.choose(entry.data,path)});
}

export function ResearchResults(props) {
  if (!props.project?.id || !props.session?.id) return h("p",{role:"status"},"请选择项目和会话。");
  return h(Overview,props);
}
