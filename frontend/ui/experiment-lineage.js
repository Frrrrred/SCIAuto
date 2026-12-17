// Derived from one freshly checked experiment. Navigation here is local and read-only.
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";

const React=react(),h=React.createElement;
const muted="text-[11px] text-muted-foreground";
const details="min-w-0 space-y-1";
const label={direct:"直接变化",downstream:"受上游影响",unchanged:"未发现变化",unknown:"未核实"};
const affected=step=>step.state==="direct" || step.state==="downstream";
const hasText=v=>typeof v==="string" && !!v.trim();
const digest=v=>typeof v==="string" && /^[0-9a-f]{64}$/.test(v);
const integer=v=>Number.isSafeInteger(v) && v>=0;
const all=(items,valid)=>Array.isArray(items) && items.every(valid);
const names=list=>list.join("、") || "无";

function uniqueNodes(items,valid) {
  return all(items,s=>hasText(s?.node) && valid(s)) && new Set(items.map(s=>s.node)).size===items.length;
}

export function validImpact({impact,left,right}) {
  if (impact===undefined) return true; // Earlier comparisons predate dependency analysis.
  if (!uniqueNodes(impact?.before,affected) || !uniqueNodes(impact.after,affected)) return false;
  if (impact.status==="compared") return [left,right].every(side=>["verified","changed"].includes(side.status));
  return impact.status==="unverified" && !impact.before.length && !impact.after.length;
}

function sideImpact(side,name,items) {
  const matching=state=>names(items.filter(s=>s.state===state).map(s=>s.node));
  return h("p",{"data-impact-side":side},name," · 直接变化 ",matching("direct")," · 潜在下游影响 ",matching("downstream"));
}

export function VersionImpact({impact}) {
  const {status,before,after}=impact;
  const known=status==="compared";
  return h("details",{"data-experiment-impact":status,className:details},
    h("summary",{className:muted+" cursor-pointer"},"版本变更影响 · ",
      known?"基准 "+before.length+" 个节点 · 对照 "+after.length+" 个节点":"未核实"),
    known? h(React.Fragment,null,sideImpact("before","基准",before),sideImpact("after","对照",after),
      h("p",{className:muted},"按版本间的字段和依赖变化判断潜在影响，不作因果推断。")):
      h("p",{className:muted},"依赖证据不完整，无法判断版本变更影响。"));
}

function transferred(node,parent,path) {
  if (!hasText(path) || !Object.hasOwn(node.inputs,path)) return false;
  const value=node.inputs[path];
  if (Object.hasOwn(parent.outputs,path)) return parent.outputs[path]===value;
  // The Windows producer may have used another casing. Only validate a server-declared edge.
  return Object.entries(parent.outputs).some(([name,sha])=>sha===value && name.toLowerCase()===path.toLowerCase());
}

function validEdge(edge,node,prior) {
  const parent=prior.get(edge.node);
  if (!parent || typeof edge.after!=="boolean" || !Array.isArray(edge.files)) return false;
  if (!edgeKind(edge)) return false;
  return new Set(edge.files).size===edge.files.length &&
    edge.files.every(path=>transferred(node,parent,path));
}

function edgeKind(edge) {
  if (Object.hasOwn(edge,"referenceSha256")) return digest(edge.referenceSha256);
  return edge.after || edge.files.length>0;
}

function matchesChanges(current,impacted) {
  const changes=new Set(current.changedNodes);
  return (current.status==="changed")===(impacted.size>0) && changes.size===impacted.size &&
    [...changes].every(node=>impacted.has(node));
}

function validGraph({lineage,nodes,current}) {
  if (lineage.status!==current.status) return false;
  const direct=new Set(current.changes.map(c=>c.node)), impacted=new Set(),prior=new Map();
  for (const [i,step] of lineage.steps.entries()) {
    if (!uniqueNodes(step.parents,p=>validEdge(p,nodes[i],prior))) return false;
    const inherited=step.parents.some(p=>impacted.has(p.node));
    if (step.state!==(direct.has(step.node)?"direct":inherited?"downstream":"unchanged")) return false;
    if (affected(step)) impacted.add(step.node);
    prior.set(step.node,nodes[i]);
  }
  return current.changes.every(c=>prior.has(c.node)) && matchesChanges(current,impacted);
}

const documentNames={typ:"Typst",tex:"LaTeX"};
const position=n=>integer(n) && n>0;
const identifier=s=>typeof s==="string" && /^[a-f0-9]{32}$/.test(s);
const documentRef=item=>Object.hasOwn(documentNames,item?.kind) && position(item.rev);
const figureRef=item=>identifier(item?.id) && identifier(item.version);
function validFigure(item,nodes) {
  if (!figureRef(item) || typeof item.affected!=="boolean" || !hasText(item.path)) return false;
  if (!["input","output"].includes(item.role)) return false;
  const node=nodes.get(item.node);
  return node && Object.hasOwn(node[item.role+"s"],item.path);
}

function validLocator(c) {
  return documentRef(c) && position(c.line) && position(c.column) &&
    (!Object.hasOwn(c,"sourceIndex") || position(c.sourceIndex));
}

function validClaim(c,figures,docs) {
  if (!validLocator(c) || figures.get(c.figureId)?.role!=="output") return false;
  const matches=docs.filter(d=>d.kind===c.kind && d.rev===c.rev)
    .flatMap(d=>d.attachments).filter(a=>a.id===c.figureId);
  return matches.length>0 && matches.every(a=>!a.ambiguous && a.version===matches[0].version);
}

function validLinks(links,nodes) {
  if (typeof links?.partial!=="boolean" || !all(links.figures,f=>validFigure(f,nodes))) return false;
  const figures=new Map(links.figures.map(f=>[f.id,f]));
  const attachment=a=>figureRef(a) && figures.has(a.id) && typeof a.ambiguous==="boolean";
  if (!all(links.manuscripts,d=>documentRef(d) && all(d.attachments,attachment))) return false;
  return figures.size===links.figures.length && all(links.claims,c=>validClaim(c,figures,links.manuscripts));
}

function boundMetric(metric,nodes) {
  if (metric.issue) return true;
  const node=nodes.get(metric.node),bindings=metric.bindings;
  if (!node || !bindings || !Object.values(node.outputs).includes(metric.sourceSha256)) return false;
  return Object.values(node.inputs).includes(bindings.datasetSha256) &&
    ["sample","split","independentUnit","baseline","uncertaintyRule"].every(k=>digest(bindings[k])) &&
    (!Object.hasOwn(bindings,"baselineVersion") || digest(bindings.baselineVersion));
}

function consistentSteps(steps,nodes) {
  return uniqueNodes(steps,s=>Array.isArray(s.parents)) && steps.length===nodes.length &&
    steps.every((step,i)=>step.node===nodes[i].id);
}

function unavailable(lineage,current) {
  return !["verified","changed"].includes(current.status) && lineage.links===null &&
    lineage.steps.every(s=>s.state==="unknown" && !s.parents.length);
}

function boundGraph({lineage,item,nodes}) {
  return lineage?.format==="sciauto.experiment-lineage.v1" && lineage.versionId===item.id &&
    consistentSteps(lineage.steps,nodes);
}

export function validLineage(check,requested) {
  if (!Object.hasOwn(check,"lineage")) return !requested;
  if (!boundGraph(check)) return false;
  const {lineage:l,nodes}=check;
  const known=new Map(nodes.map(n=>[n.id,n]));
  if (!check.metrics.every(m=>boundMetric(m,known))) return false;
  if (l.status==="unverified") return unavailable(l,check.current);
  if (!["verified","changed"].includes(l.status) || !validGraph(check)) return false;
  return requested?validLinks(l.links,known):l.links===null;
}

function neighborhood(steps,id) {
  // Parents were validated against the preceding nodes. Two passes cover transitive paths.
  const upstream=new Set(),downstream=new Set();
  for (const step of [...steps].reverse())
    if (step.node===id || upstream.has(step.node)) for (const edge of step.parents) upstream.add(edge.node);
  for (const step of steps)
    if (step.parents.some(p=>p.node===id || downstream.has(p.node))) downstream.add(step.node);
  return {upstream,downstream};
}

function Focus({id,check}) {
  const {steps}=check.lineage;
  const {upstream,downstream}=neighborhood(steps,id);
  const ids=steps.map(s=>s.node);
  const outputs=steps.flatMap((s,i)=>affected(s) && (s.node===id || downstream.has(s.node))?
    Object.keys(check.nodes[i].outputs):[]);
  return h("div",{"data-lineage-selection":id,role:"status",className:muted},
    h("p",null,"上游 · ",names(ids.filter(n=>upstream.has(n)))),
    h("p",null,"下游 · ",names([...downstream])),
    h("p",null,"本节点和下游受影响输出 · ",names(outputs)));
}

function edgeInfo(edge) {
  const reasons=[];
  if (edge.after) reasons.push("步骤依赖");
  if (edge.files.length) reasons.push("文件传递 "+names(edge.files));
  if (edge.referenceSha256) reasons.push("参数引用");
  return h("div",{key:edge.node,"data-lineage-parent":edge.node,className:muted},
    edge.node," → ",reasons.join(" · "),
    edge.referenceSha256 && h("details",null,h("summary",{className:"cursor-pointer"},"引用绑定摘要"),
      digests({referenceSha256:"SHA-256"},edge)));
}

function directChange(change,i) {
  const role={input:"输入",output:"输出",environment:"运行环境"}[change.role];
  return h("p",{key:i},role,change.status==="missing"?"缺失":"已变化",change.path && " · "+change.path);
}

function Step({step,check,selected,focus}) {
  const {node,state}=step;
  return h("div",{"data-lineage-node":node,"data-lineage-state":state,className:details},
    h("div",{className:"flex min-w-0 flex-wrap items-center gap-1.5"},
      state==="unknown"?node:h(Button,{type:"button",size:"sm",variant:"outline",
        style:{whiteSpace:"normal",overflowWrap:"anywhere",maxWidth:"100%",height:"auto",minHeight:"1.7rem"},
        "data-lineage-focus":node,"aria-label":"聚焦节点 "+node,"aria-pressed":selected,
        onClick:()=>focus(selected?null:node)},node),
      h("span",null,label[state])),
    state==="direct" && check.current.changes.filter(c=>c.node===node).map(directChange),
    step.parents.map(edgeInfo),
    selected && h(Focus,{id:node,check}));
}

const metricKeys={sourceSha256:"指标来源",datasetSha256:"数据文件",sample:"样本",split:"数据划分",
  independentUnit:"独立单位",baseline:"基线",baselineVersion:"基线版本",uncertaintyRule:"不确定性规则"};
const runtimeKeys={environmentSha256:"环境",packageRevision:"依赖版本",launcherPathSha256:"启动器路径",launcherStamp:"启动器版本"};
function digests(labels,values) {
  return Object.entries(labels).filter(([k])=>digest(values[k])).map(([key,name])=>
    h("p",{key},name," · ",h("span",{"data-lineage-hash":key,className:"font-mono",
      style:{userSelect:"all"}},values[key])));
}

function metricEvidence(m,i) {
  if (m.issue) return null;
  return h("details",{key:i,"data-lineage-metric":m.node,className:details},
    h("summary",{className:muted+" cursor-pointer"},"历史指标 · ",m.node," · ",m.metric," ",m.value," ",m.unit),
    h("p",{className:muted},"SHA-256 仅对应记录时的声明与文件，未检查数据泄漏，未独立复现。"),
    digests(metricKeys,{...m.bindings,sourceSha256:m.sourceSha256}));
}

function runtimeEvidence({id,runtime}) {
  if (!runtime?.transport) return null;
  return h("details",{key:id,"data-lineage-runtime":id,className:details},
    h("summary",{className:muted+" cursor-pointer"},"运行环境 · ",id," · ",runtime.transport," ",runtime.language," ",runtime.version),
    h("p",{className:muted},"仅展示历史环境摘要，未核验当前依赖包。",integer(runtime.timeoutSec) && "超时 "+runtime.timeoutSec+" 秒。"),
    digests(runtimeKeys,runtime));
}

function documentTitle(item) {
  return documentNames[item.kind]+" · 第 "+item.rev+" 版";
}

function claimRow(c,i) {
  return h("p",{key:i},"已绑定数值 · ",c.figureId," · ",documentTitle(c)," · ",
    c.sourceIndex && "来源文件 #"+c.sourceIndex+" · ","第 ",c.line," 行第 ",c.column," 列");
}

function LinkedResults({links}) {
  const {partial,figures,manuscripts,claims}=links;
  return h("div",{"data-lineage-links":partial?"partial":"complete",className:details},
    h("p",{role:"status"},"图件 ",figures.length," · 文稿 ",manuscripts.length," · 论断 ",claims.length),
    h("p",{className:muted},"仅查同会话可见记录。文件匹配为候选关联，已绑定的数值位置仍需人工复核。"),
    partial && h("p",null,"仅部分关联可核对，缺失项不能视为无影响。"),
    figures.map((f,i)=>h("p",{key:i},"图件 ",f.id," · ",f.version,f.affected?" · 可能受影响":" · 暂未发现影响",
      " · ",f.node,f.role==="input"?" 输入 ":" 输出 ",f.path)),
    manuscripts.map((d,i)=>h("div",{key:i},h("p",null,documentTitle(d)),
      d.attachments.map((a,j)=>h("p",{key:j,className:muted},"附件 ",a.id," · ",a.version,a.ambiguous && " · 匹配有歧义")))),
    claims.length>0 && h("p",{className:muted},"行列对应绑定时的来源，可能位于文稿子文件。",
      claims.some(c=>c.sourceIndex) && "序号仅用于区分本次核对的来源文件。"),
    claims.map(claimRow));
}

export function Lineage({check,links,disabled}) {
  const [focus,setFocus]=React.useState(null);
  const {status,steps}=check.lineage;
  const unknown=status==="unverified";
  const count=state=>steps.filter(s=>s.state===state).length;
  return h("details",{"data-experiment-lineage":status,className:details},
    h("summary",{className:muted+" cursor-pointer"},"证据与影响 · 只读 · ",
      unknown?"未核实":steps.length+" 个节点 · 直接变化 "+count("direct")+" · 受上游影响 "+count("downstream")),
    h("p",{className:muted},unknown?"原修订或证据不完整，无法判断依赖与影响。":
      "点选节点查看上下游。文件传递仅按声明路径和摘要匹配，未核实未声明的读写。"),
    steps.map(step=>h(Step,{key:step.node,step,check,selected:!unknown && step.node===focus,focus:setFocus})),
    check.metrics.map(metricEvidence),check.nodes.map(runtimeEvidence),
    !unknown && h(Button,{size:"sm",variant:"outline",type:"button","data-experiment-action":"links",
      disabled,onClick:links},"核对基准版本关联成果"),
    check.lineage.links && h(LinkedResults,{links:check.lineage.links}));
}
