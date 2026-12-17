import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { decode, digest } from "./figure-package.js";
import { SemanticComparison } from "./semantic-comparison.js";
import { ExecutionDetails, validExecution } from "./program-review.js";
import { Publication } from "./workflow-publication.js";
import { validSource, fromVersion, viewAction, historyAction, backupAction, reviewAction, applyAction, versionView, versionPanel } from "./workflow-versions.js";

const React=react(), h=React.createElement;
const identifier=value=>typeof value==="string" && /^[a-f0-9]{32}$/.test(value);
const hash=value=>typeof value==="string" && /^[a-f0-9]{64}$/.test(value);
const names=value=>Array.isArray(value) && value.every(item=>typeof item==="string" && item.trim());
const sameSet=(items,expected)=>items.length===expected.length && new Set(items).size===items.length &&
  expected.every(item=>items.includes(item));

function validStep(node,tools) {
  if (!node || tools.get(node.id)!==node.tool || node.environment!=="local") return false;
  if (!names(node.inputs) || !names(node.outputs)) return false;
  if (node.tool==="sciauto_read_file") return !node.code && node.downstream===undefined &&
    node.packages===undefined && node.packageRevision===undefined && node.packageProofs===undefined;
  if (node.packages!==undefined && (!names(node.packages) || !node.packages.length ||
      node.packages.length>32 || !node.packages.every(n=>/^[a-z][a-z0-9-]{0,39}$/.test(n)))) return false;
  if (node.packageRevision!==undefined && (!node.packages || !hash(node.packageRevision))) return false;
  if (node.packageProofs!==undefined && (!node.packageRevision || typeof node.packageProofs!=="string" ||
      node.packageProofs.length!==17*node.packages.length || !/^(?:[vm][a-f0-9]{16})+$/.test(node.packageProofs))) return false;
  if (node.downstream!==undefined && (!node.packageRevision || !names(node.downstream) ||
      new Set(node.downstream).size!==node.downstream.length)) return false;
  return node.tool==="sciauto_run_python" && validExecution(node) && typeof node.code==="string" && node.code.trim();
}

const all=(array,test)=>Array.isArray(array) && array.every(test);

function validScope(plan,tools,changedNodes) {
  if (!plan.nodes?.length || !all(plan.nodes,n=>validStep(n,tools))) return false;
  const order=new Map(plan.nodes.map((node,i)=>[node.id,i]));
  if (plan.nodes.some((n,i)=>n.downstream?.some(id=>!(order.get(id)>i)))) return false;
  const kept=[...tools.keys()].filter(id=>!changedNodes.includes(id));
  return sameSet(plan.nodes.map(n=>n.id),changedNodes) && names(plan.kept) && sameSet(plan.kept,kept);
}

function validImpact(plan) {
  if (!plan.impact) return true;
  const {outputs,papers,attachmentScan:scan}=plan.impact;
  if (scan && (![scan.checked,scan.total,scan.batches].every(n=>Number.isSafeInteger(n) && n>=0)
    || scan.checked>scan.total)) return false;
  return names(outputs) && sameSet(outputs,plan.nodes.flatMap(step=>step.outputs)) &&
    all(papers,p=>["typ","tex"].includes(p?.kind) && Number.isSafeInteger(p.rev) && p.rev>0 && names(p.attachments) &&
      (p.ambiguous===undefined || all(p.ambiguous,name=>p.attachments.includes(name))));
}

function validBaselines({outputBaselines:rows,modifiedOutputs,verifiedOutputs,nodes}) {
  if (rows===undefined) return true;
  return names(modifiedOutputs) && all(rows,entry=>{
    const {path,producer,consumers,workingSha256,recordedSha256,source}=entry||{};
    const expected=source==="working"?recordedSha256:source==="adopted"?workingSha256:null;
    return hash(workingSha256) && hash(recordedSha256) && workingSha256!==recordedSha256 &&
      expected && verifiedOutputs?.[path]===expected && nodes.some(n=>n.id===producer && n.outputs.includes(path)) &&
      names(consumers) && sameSet(consumers,nodes.filter(n=>n.inputs.includes(path)).map(n=>n.id));
  }) && sameSet(rows.map(row=>row.path),modifiedOutputs);
}

function validFiles(plan) {
  return validImpact(plan) && names(plan.protectedFiles) && names(plan.modifiedOutputs??[]) && names(plan.largeReferences??[]) && Number.isSafeInteger(plan.bytes) &&
    plan.bytes>=0 && plan.changes?.length && all(plan.changes,c=>typeof c?.path==="string") && validBaselines(plan);
}

function checkPlan(plan,graph,changedNodes) {
  const tools=new Map(graph.nodes.map(node=>[node.id,node.tool]));
  if (!identifier(plan?.reviewId) || !validScope(plan,tools,changedNodes) || !validFiles(plan) ||
      !all(plan.figures,f=>identifier(f?.id) && identifier(f.version)))
    throw Error("重算范围或脚本不完整，请重新核对流程。");
}

function validComparison(data) {
  return all(data?.figures,fig=>identifier(fig?.id) && Array.isArray(fig.stats)) &&
    all(data?.tables,table=>Array.isArray(table?.changes));
}

function checkResult(result,expected) {
  if (!identifier(result?.id) || !hash(result.archiveSha256) || !names(result.nodes) || !names(result.kept) ||
      !Array.isArray(result.outputs) || !validComparison(result.comparison))
    throw Error("重算结果不完整，请重新读取。");
  if (expected && !sameSet(result.nodes,expected)) throw Error("重算结果与确认范围不符。");
}

export async function checkedZip(payload,result) {
  if (payload?.resultId!==result.id || payload.sha256!==result.archiveSha256 ||
      typeof payload.base64!=="string" || !/^[^/\\:\0]+\.zip$/i.test(payload.name))
    throw Error("对比包与所选重算记录不符。");
  const bytes=decode(payload.base64);
  if (bytes[0]!==80 || bytes[1]!==75 || bytes[2]!==3 || bytes[3]!==4 || await digest(bytes)!==result.archiveSha256)
    throw Error("对比包校验失败，请重新下载。");
  return new Blob([bytes],{type:"application/zip"});
}

const badge={update:"有新图",edited:"保留原图编辑",conflict:"版本冲突",missing:"原图缺失",changed:"已变化",unchanged:"一致",schema:"列结构变化",rows:"行数变化",
  unsupported:"暂不支持对比",unavailable:"无法核对"};
const labels={slope:"斜率",intercept:"截距",sse:"残差平方和",r2:"R²",n:"样本量",mean:"均值",sd:"样本标准差"};
const packageNotice="对比包包含新旧输出、图件和带输入摘要的运行清单，分享前请检查内容。";

function BaselineNotice({path,entry,marked,toggle}) {
  if (entry) return h("div",{role:"status",className:"space-y-1 rounded-lg border p-2"},
    h("strong",null,path+" · "+(entry.source==="adopted"?"已核验采用记录":"工作文件来源未确认")),
    h("p",null,"原运行 "+entry.recordedSha256.slice(0,12)+" → 当前文件 "+entry.workingSha256.slice(0,12)),
    h("p",null,"当前文件保留作对比。"+(entry.consumers.length?
      entry.consumers.join("、")+" 在副本中使用 "+entry.producer+" 的新输出。请核对是否需要保留人工修正。":"")),
    entry.source==="working" && h("div",{className:"flex flex-wrap items-center gap-2"},
      h(Button,{type:"button",variant:"outline",size:"sm","aria-pressed":marked,onClick:toggle},
        marked?"取消人工修正标记":"标记为人工修正"),
      h("span",null,"标记随本次重算对比包保存，原件保持不变。")));
  return h("p",{role:"status",className:"text-destructive"},
    path+" 已偏离上次运行结果，按重算前的工作文件对比。");
}

function PackageEvidence({node}) {
  const {packages,packageProofs:proofs,packageRevision:revision,downstream}=node;
  const selected=state=>packages.filter((_,i)=>proofs?.[17*i]===state).join("、");
  const recorded=selected("v"), missing=selected("m");
  return h("div",{role:"status"},
    h("p",null,"依赖包　"+packages.join("、")+(revision?" · 原版本摘要 "+revision.slice(0,12):
      " · 原回执未记录依赖包版本，请先人工核对环境。")),
    recorded && h("p",null,"原运行有版本记录　"+recorded),
    missing && h("p",null,"原运行未找到版本元数据　"+missing+"。请核对是否需要这些包。"),
    revision && !proofs && h("p",null,"原回执仅支持整组核对，无法定位单个包。"),
    revision && h("p",null,downstream?"确认后在首个脚本运行前核对，执行后再复核。下游步骤　"+
      (downstream.join("、")||"无"):"副本执行后核对，版本不符将停止发布。"));
}

function Impact({info}) {
  const scan=info.attachmentScan;
  return h("section",{className:"space-y-1 rounded-lg border p-2 break-words"},
    h("strong",null,"影响范围"),
    h("p",null,"输出文件　"+info.outputs.join("、")),
    scan && h("p",null,"已核对图件版本 "+scan.checked+" / "+scan.total+"，共 "+scan.batches+" 批"),
    info.papers.map(p=>h("div",{key:p.kind},
      h("p",null,(p.kind==="typ"?"Typst":"LaTeX")+" v"+p.rev+"　"+p.attachments.join("、")),
      !!p.ambiguous?.length && h("p",{role:"status"},"来源不唯一，请人工核对　"+p.ambiguous.join("、")))),
    !info.partial && !info.papers.length && h("p",null,"未发现匹配的已保存稿件附件。"),
    h("p",{className:"text-muted-foreground"},"按已保存的附件内容追踪，重算不会改写稿件。"),
    info.partial && h("p",{role:"status"},"部分关联未能核对，请另查原稿和图件。"));
}

function usePanelPosition(block,id) {
  const panel=React.useRef(null);
  React.useLayoutEffect(()=>{panel.current?.scrollIntoView?.({block});},[block,id]);
  return panel;
}

function Review({plan,run,cancel}) {
  const [manual,mark]=React.useState([]);
  const panel=usePanelPosition("nearest",plan.reviewId);
  return h("section",{ref:panel,"aria-label":"重算范围确认",className:"space-y-2 rounded-xl border p-3 break-words"},
    h("strong",null,"重算 "+plan.nodes.length+" 步，保留 "+plan.kept.length+" 步"),
    h("p",null,"变更文件　"+[...new Set(plan.changes.map(item=>item.path+(item.status==="missing"?"（缺失）":"")))].join("、")),
    plan.impact && h(Impact,{info:plan.impact}),
    h("p",null,"输入及原件合计 "+plan.bytes.toLocaleString("zh-CN")+" 字节"),
    h("p",null,"保留步骤　"+(plan.kept.join("、") || "无")),
    h("p",null,"原件保护　"+(plan.protectedFiles.join("、") || "无可用原件")),
    !!plan.largeReferences?.length && h("p",{role:"status"},
      "脚本关联文件超过普通脚本核验上限，将复核摘要和表格结构。请检查 "+plan.largeReferences.join("、")+
      "。大表需使用英文标识符表头、首列为数值，其余为数值或简单分组码，每行至多 255 个字符，不含引号。"),
    plan.modifiedOutputs?.map(path=>h(BaselineNotice,{key:path,path,entry:plan.outputBaselines?.find(row=>row.path===path),
      marked:manual.includes(path),toggle:()=>mark(paths=>paths.includes(path)?paths.filter(p=>p!==path):[...paths,path])})),
    h("p",null,"关联图件　"+(plan.figures.map(f=>f.path+" · "+f.id.slice(0,8)+" / "+f.version.slice(0,8)).join("、") || "无")),
    plan.figuresPartial && h("p",{role:"status"},"部分图件未能核对，将不参与对比。"),
    plan.nodes.map(node=>h("article",{key:node.id,className:"space-y-1 border-t pt-2"},
      h("strong",null,node.id+" · "+(node.code?"本机 Python":"本机读取文件")),
      h("p",null,"输入　"+(node.inputs.join("、")||"无")+"　输出　"+(node.outputs.join("、")||"无")),
      node.code && h(ExecutionDetails,{node,recompute:true}),
      node.code && node.packages && h(PackageEvidence,{node}),
      node.code && h("pre",{tabIndex:0,"aria-label":node.id+" 脚本原文",
        className:"max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-background p-2"},node.code))),
    h("p",null,"仅执行可信脚本。本机临时目录不提供沙箱隔离，脚本仍可能访问目录外的文件。失败后不会自动重试。"),
    h("p",{className:"text-muted-foreground"},"新结果另存，原工作流、图件和稿件保持不变。"+packageNotice),
    h("div",{className:"flex flex-wrap justify-end gap-2"},
      h(Button,{type:"button",size:"sm",variant:"outline",onClick:cancel},"取消"),
      h(Button,{type:"button",size:"sm",onClick:()=>run(manual)},"确认重算")));
}

function estimate(value) {
  const text=String(value??"—");
  if (text.length<=16 || !/^-?\d+\.\d+$/.test(text)) return text;
  const number=Number(text);
  if (!Number.isFinite(number) || number===0) return text;
  return "≈"+Number(number.toPrecision(8));
}

function Change({title,item,stat=false}) {
  const describe=fmt=>title+"　"+fmt(item.before)+" → "+fmt(item.after)+
    (item.delta==null?"":"　差值 "+fmt(item.delta));
  const exact=describe(value=>value??"—");
  const short=stat?describe(estimate):exact;
  if (short===exact) return h("p",{className:"tabular-nums"},exact);
  return h("details",{className:"tabular-nums"},
    h("summary",{className:"cursor-pointer",title:"展开查看完整数值"},short),
    h("p",{className:"break-all text-muted-foreground"},exact));
}

function TableDiff({table}) {
  return h("section",{className:"space-y-1 border-t pt-2"},
    h("strong",null,table.path+" · "+(badge[table.status] || "待核对")),
    table.beforeRows!=null && table.afterRows!=null &&
      h("p",null,"数据行数 "+table.beforeRows+" → "+table.afterRows),
    Number.isSafeInteger(table.changedRows) && Number.isSafeInteger(table.changedCells) &&
      h("p",null,"已逐行核对全表，"+table.changedRows.toLocaleString("zh-CN")+" 行、"+
        table.changedCells.toLocaleString("zh-CN")+" 个单元格有差异。"),
    table.notice && h("p",null,table.notice),
    table.changes.some(item=>item.delta!=null) && h("p",{className:"text-muted-foreground"},
      (table.notice?"":"按数据行位置比较，未按样本编号对齐。")+"差值为新值减旧值。"),
    h("div",{className:"max-h-48 overflow-auto"},table.changes.map((item,i)=>
      h(Change,{key:i,item,title:"第 "+item.row+" 行 · "+item.column}))),
    table.truncated && h("p",null,"仅显示部分差异。"));
}

const validTick=v=>typeof v==="string" && v.length<=7 && /^-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(v) &&
  Number.isFinite(Number(v));

function axisOK(axis) {
  if(typeof axis?.label!=="string" || !axis.label || axis.label.length>32)return false;
  const t=axis.ticks;
  if(!Array.isArray(t) || ![1,2].includes(t.length))return false;
  return t.every(validTick) && (t.length===1 || Number(t[0])<Number(t[1]));
}

const pixel=(n,min,max)=>Number.isFinite(n) && n>=min && n<=max;
const projected=p=>Array.isArray(p) && p.length===2 && pixel(p[0],78,560) && pixel(p[1],48,210);
const segment=line=>Array.isArray(line) && line.length===2 && line.every(projected);

const geometryOK=(points,lines)=>points.every(projected) && lines.every(segment);

function panelOK(panel,method) {
  const {points,lines}=panel || {};
  if(!Array.isArray(points) || !points.length || points.length>256 || !Array.isArray(lines))return false;
  const valid=method==="ols"?points.length>=3 && lines.length===1:lines.length===points.length;
  return valid && geometryOK(points,lines);
}

function projection(figure) {
  const {sharedAxes:axes,method}=figure;
  if(!axes || figure.edited!==false || figure.status!=="changed" || !["ols","mean-sd"].includes(method))return null;
  if(!axisOK(axes.x) || !axisOK(axes.y))return null;
  return panelOK(axes.before,method) && panelOK(axes.after,method)?axes:null;
}

function SharedChart({frame,axes,method,label}) {
  const color=method==="ols"?"#b75937":"#596b80";
  const {x,y}=axes;
  return h("svg",{viewBox:"0 0 640 280",role:"img","aria-label":label+" · 统一坐标辅助图",
    fill:"#111827",fontSize:16,style:{display:"block",width:"100%",backgroundColor:"#fff"},className:"rounded-lg border"},
    h("text",{x:76,y:25},y.label),h("text",{x:320,y:266,textAnchor:"middle"},x.label),
    h("path",{d:"M68 40V222H575",fill:"none",stroke:"#64748b"}),
    x.ticks.map((v,i)=>h("text",{key:"x"+i,x:x.ticks.length===1?319:[78,560][i],y:243,textAnchor:"middle"},v)),
    y.ticks.map((v,i)=>h("text",{key:"y"+i,x:62,y:y.ticks.length===1?129:[210,48][i],fontSize:12,textAnchor:"end"},v)),
    frame.lines.map(([[x1,y1],[x2,y2]],i)=>h("line",{key:"l"+i,x1,y1,x2,y2,stroke:color,strokeWidth:2})),
    frame.points.map(([cx,cy],i)=>h("circle",{key:"p"+i,cx,cy,r:4,fill:"#2563a5"})));
}

function PlotTools({stacked,setStacked,axes,shared,setSelected}) {
  return h("div",{className:"flex flex-wrap items-center gap-2"},
    h(Button,{type:"button",size:"sm",variant:"outline",onClick:()=>setStacked(v=>!v)},
      stacked?"并排对照":"上下对照"),
    axes && h(Button,{type:"button",size:"sm",variant:"outline","aria-pressed":shared,
      onClick:()=>setSelected(shared?null:axes)},shared?"恢复原坐标":"统一坐标"),
    h("span",{className:"text-muted-foreground"},shared?
      "辅助图按相同坐标范围重绘，刻度为简写。采用和导出仍保留原图。":"两图的坐标范围可能不同，请核对轴刻度和统计值。"));
}

function PlotPair({figure}) {
  const [stacked,setStacked]=React.useState(false);
  const [selected,setSelected]=React.useState(null);
  const axes=projection(figure), shared=!!axes && axes===selected;
  const columns=stacked?"1fr":"repeat(auto-fit,minmax(min(210px,100%),1fr))";
  return h("div",{className:"space-y-1"},
    figure.oldSvg && figure.newSvg && h(PlotTools,{stacked,setStacked,axes,shared,setSelected}),
    h("div",{style:{display:"grid",gap:"8px",gridTemplateColumns:columns}},
      [[figure.oldSvg,"原图","before"],[figure.newSvg,"重算图","after"]].map(([src,label,side])=>src &&
        h("figure",{key:label,className:"min-w-0",style:{margin:0}},
          h("figcaption",{className:"text-muted-foreground"},label),
          shared?h(SharedChart,{axes,frame:axes[side],label,method:figure.method}):
          h("img",{alt:label+" · "+figure.path,src:"data:image/svg+xml;base64,"+src,
            style:{backgroundColor:"#fff",display:"block",width:"100%"},className:"rounded-lg border"})))));
}

function FigureDiff({figure}) {
  return h("section",{className:"space-y-1.5 border-t pt-2"},
    h("strong",null,"图 "+figure.id.slice(0,8)+" · "+figure.path+" · "+(badge[figure.status] || "待核对")),
    figure.notice && h("p",null,figure.notice),
    figure.edited && figure.newSvg && h("p",null,"原图含人工编辑，新图按原始绘图设置生成，不复制人工编辑。"),
    h(PlotPair,{figure}),
    h("div",{className:"max-h-48 overflow-auto"},figure.stats.map((item,i)=>
      h(Change,{key:i,item,stat:true,title:labels[item.name]??item.name}))));
}

function Source({source}) {
  return h("div",{className:"space-y-1 border-b pb-2 break-words"},
    h("strong",null,"采用版本 "+source.versionId.slice(0,8)+" · 来源 "+source.resultId.slice(0,8)),
    h("p",null,"仅查看采用时的输入、脚本摘要和运行环境。当前文件可能已变化。"),
    Object.entries(source.inputs).map(([path,sha])=>h("p",{key:path,title:sha},path+" · "+sha.slice(0,12))),
    source.steps.map(step=>h("p",{key:step.id,title:step.codeSha256},step.id+
      (step.codeSha256?" · 脚本摘要 "+step.codeSha256.slice(0,12)+" · Python "+(step.version || "版本未记录"):"")+
      (step.packageRevision?" · 依赖包摘要 "+step.packageRevision.slice(0,12):""))));
}

function Output({row}) {
  const {path,beforeSha256:before,afterSha256:after,recordedSha256:original}=row;
  return h("div",null,
    h("p",{title:(before||"无原件")+" → "+after},
      path+" · "+(!before?"缺少原件":before===after?"文件一致":"文件已变化")),
    row.manualCorrection===true && h("strong",null,"原件已标记为人工修正"),
    before && original && original!==before && h(BaselineNotice,{path}));
}

function validPage(page,stamps,offset) {
  if (!page || page.offset!==offset || page.total!==stamps.length ||
      !page.figures?.length || typeof page.partial!=="boolean") return false;
  const end=offset+page.figures.length;
  return page.nextOffset===(end<stamps.length?end:null);
}

function checkedFigures(reply,result,offset) {
  const page=reply?.figurePage, stamps=result.comparison.deferredFigures;
  const sameScope=reply && reply.resultId===result.id &&
    ["workflowId","workflowRevision","archiveSha256"].every(k=>reply[k]===result[k]);
  const linked=(item,i)=>Array.isArray(item?.stats) && stamps[offset+i] &&
    ["id","version","path","figureSha256"].every(k=>item[k]===stamps[offset+i][k]);
  if (!sameScope || !validPage(page,stamps,offset) || !all(page.figures,linked))
    throw Error("图件与所选重算记录不符，请重新打开。");
  return page;
}

function useFigurePage(result,query,source) {
  const [page,setPage]=React.useState(null), [loading,setLoading]=React.useState(false);
  const [error,setError]=React.useState("");
  const offset=page?page.nextOffset:0;
  async function next() {
    setLoading(true);setError("");
    try {
      const reply=await query("result",{resultId:result.id,figureOffset:offset,
        ...(source?{versionId:source.versionId}:{})});
      setPage(checkedFigures(reply,result,offset));
    } catch(err) {setError(err.message || "读取图件失败，请重试。");}
    finally {setLoading(false);}
  }
  function reset() {setPage(null);setError("");}
  return {page,loading,error,offset,next,reset};
}

function FigurePages({result,query,busy,source}) {
  const {figures,deferredFigures}=result.comparison;
  const {page,loading,error,offset,next,reset}=useFigurePage(result,query,source);
  const shown=page?page.figures:figures;
  const start=page?figures.length+page.offset:0;
  const disabled=busy||loading;
  return h("div",{className:"space-y-2"},
    h("p",{role:"status"},"图件 "+(start+1)+"–"+(start+shown.length)+" / "+(figures.length+deferredFigures.length)+
      "。首批以外的图件按归档数据只读重绘，仅供复核，不写入对比包或替换原件。"),
    h("div",{className:"flex flex-wrap gap-2"},
      page && h(Button,{size:"sm",disabled,onClick:reset},"返回首批图件"),
      offset!==null && h(Button,{size:"sm",disabled,onClick:next},loading?"核对图件中…":"查看下一批图件")),
    error && h("p",{role:"alert"},error),
    page?.partial && h("p",{role:"status"},"本批有图件未能核对，请检查版本和绘图条件。"),
    shown.map(figure=>h(FigureDiff,{key:figure.id,figure})));
}

function Comparison({result,download,adopt,close,busy,query,source,backLabel,writable}) {
  const {comparison}=result;
  const panel=usePanelPosition("start",result.id);
  return h("section",{ref:panel,"aria-label":"重算结果对比",className:"min-w-0 space-y-2 rounded-xl border p-3 break-words"},
    source && h(Source,{source}),
    h("strong",{title:result.createdAt},"重算记录 · "+new Date(result.createdAt).toLocaleString("zh-CN")),
    h("p",null,"重算 "+result.nodes.join("、")+"　保留 "+(result.kept.join("、")||"无")),
    h("p",null,"这是重算时的快照。采用记录可在成果版本中查看，图件与稿件需单独更新。"),
    result.outputs.map(row=>h(Output,{key:row.path,row})),
    comparison.tables.map(table=>h("div",{key:result.id+"/"+table.path,className:"space-y-2"},
      h(TableDiff,{table}),
      result.outputs.some(row=>row.path===table.path && hash(row.beforeSha256)) &&
        h(SemanticComparison,{table,busy,
          query:(...args)=>semantic(result,query,table.path,...args),
          manage:writable && !source ? params=>checkpoint(result,query,table.path,params) : undefined,
          control:(id,intent)=>semanticControl(result,query,table.path,id,intent)}))),
    comparison.deferredFigures?.length ?
      h(FigurePages,{key:result.archiveSha256,result,query,busy,source}) :
      comparison.figures.map(figure=>h(FigureDiff,{key:figure.id,figure})),
    comparison.partial && h("p",{role:"status"},"部分明细或图件未展示。已逐行核对的表格以全表计数为准。"),
    h("p",{className:"text-muted-foreground"},packageNotice),
    h("div",{className:"flex flex-wrap gap-2"},
      adopt && h(Button,{type:"button",size:"sm",disabled:busy,onClick:adopt},"预览采用"),
      download && h(Button,{type:"button",size:"sm",disabled:busy,onClick:download},"下载对比包"),
      h(Button,{type:"button",variant:"outline",size:"sm",disabled:busy,onClick:close},backLabel || (source?"返回成果版本":"关闭对比"))));
}

const previewAction="workflow-recompute-preview", runAction="workflow-recompute";

function matched(response,scope) {
  if (response?.workflowId!==scope.workflowId || response.workflowRevision!==scope.workflowRevision)
    throw Error("重算记录与所选流程版本不符，请刷新流程。");
}

function interpret(response,scope,graph,changedNodes,action,params) {
  if (action===previewAction) {
    matched(response?.plan,scope);
    checkPlan(response.plan,graph,changedNodes);
    return {plan:response.plan};
  }
  const result=response?.result;
  matched(result,scope);
  checkResult(result,params.approval?.nodes);
  if (action===runAction) {
    const marked=result.outputs.filter(row=>row?.manualCorrection===true).map(row=>row.path);
    if (!sameSet(marked,params.approval.manualCorrections||[]))
      throw Error("人工修正标记与确认内容不符，请重新核对原件和对比包。");
  }
  if (params.resultId && params.resultId!==result.id) throw Error("重算记录编号不符。");
  return {result};
}

function verifyClaim(reply,scope,claim) {
  const {result,source}=reply;
  matched(result,scope);
  checkResult(result);
  const file=result.outputs.find(item=>item.path===claim.path);
  const matches=source?.versionId===claim.versionId && result.id===claim.resultId && source.resultId===result.id &&
    validSource(source,result.nodes) && file?.afterSha256===claim.dataSha256 &&
    Object.entries(claim.inputs).every(([path,sha])=>source.inputs[path]===sha);
  if (!matches) throw Error("数值的来源与重算记录不符。");
  return {result,source};
}

function useClaimSource(scope,claim,read,downloads) {
  const [view,setView]=React.useState(null), [error,setError]=React.useState("");
  const [busy,setBusy]=React.useState(false);
  const live=React.useRef(false);
  const ids={resultId:claim.resultId,versionId:claim.versionId};
  React.useEffect(()=>{
    live.current=true;
    read(viewAction,ids).then(reply=>verifyClaim(reply,scope,claim))
      .then(next=>{if(live.current)setView(next);})
      .catch(err=>{if(live.current)setError(err.message || "未能核对来源。");});
    return ()=>{live.current=false;};
  },[]);
  async function save() {
    setBusy(true);setError("");
    try {
      const reply=await read(viewAction,{...ids,download:true});
      await deliver(reply,view.result,downloads,()=>live.current);
    } catch(err) {if(live.current)setError(err.message || "下载失败。");}
    finally{if(live.current)setBusy(false);}
  }
  return {view,error,busy,save};
}

export function ClaimComparison({scope,claim,read,back,downloads}) {
  const {view,error,busy,save}=useClaimSource(scope,claim,read,downloads);
  return h("section",{className:"space-y-2 text-xs"},
    error && h("p",{role:"alert",className:"text-destructive"},error),
    !view && !error && h("p",{role:"status"},"正在核对采用版本和归档…"),
    view ? h(Comparison,{...view,busy,close:back,backLabel:"返回科研成果",
      query:(op,args)=>read("workflow-recompute-"+op,args),download:downloads?.enqueueExport && save})
      : h(Button,{size:"sm",variant:"outline",onClick:back},"返回科研成果"));
}

function currentWorkflow(scope,workflow,graph) {
  return scope.chat && (!workflow?.chatId || workflow.chatId===scope.chat) &&
    workflow?.status==="complete" && graph?.status==="complete" &&
    graph.workflowId===scope.workflowId && graph.workflowRevision===scope.workflowRevision;
}

async function deliver(reply,result,downloads,current) {
  const blob=await checkedZip(reply,result);
  if (current() && !downloads.enqueueExport(reply.name,blob,"application/zip"))
    throw Error("对比包未加入下载队列。");
}

function unpack(reply,context,action,params) {
  const {scope,graph,evidence,current}=context;
  if ([reviewAction,applyAction,historyAction].includes(action))
    return versionView(reply,scope,action,params,current);
  const ready=interpret(reply,scope,graph,evidence?.changedNodes,action,params);
  if (action===viewAction && params.versionId)
    return {...ready,...fromVersion(reply,params,current.history)};
  return ready;
}

function remember(ready,setTopology) {
  if (ready.receipt) {
    setTopology(prev=>({...prev,evidence:null,impact:null,lastVersion:ready.receipt}));
  } else if (ready.result && !ready.change && !ready.source) {
    const {id,createdAt}=ready.result;
    setTopology(prev=>({...prev,lastRecompute:{id,createdAt}}));
  }
}

async function deliverBackup(reply,params,downloads,current) {
  if (reply?.versionId!==params.versionId || !hash(reply.sha256))
    throw Error("原件备份编号或摘要不匹配。");
  if (params.reviewed) {
    const {kind,rev,sha256}=params.reviewed;
    const bytes=decode(reply.base64);
    if(!["typ","tex"].includes(kind) || !Number.isSafeInteger(rev) || reply.reviewed?.rev!==rev ||
        reply.reviewed.kind!==kind || reply.sha256!==sha256 || await digest(bytes)!==sha256)
      throw Error("审阅稿与历史版本不符。");
    if(current() && !downloads.enqueueExport("reviewed-"+kind+"-v"+rev+".pdf",
        new Blob([bytes],{type:"application/pdf"}),"application/pdf")) throw Error("审阅稿未加入下载队列。");
    return;
  }
  return deliver({...reply,resultId:reply.versionId},{id:params.versionId,archiveSha256:reply.sha256},downloads,current);
}

function available(action,canPreview,writable) {
  if ([runAction,previewAction].includes(action)) return canPreview;
  if ([reviewAction,applyAction].includes(action)) return writable;
  return [viewAction,historyAction,backupAction].includes(action);
}

function launch({revision,pending,setBusy,setError,setView},action,params,current) {
  const next=++revision.current;
  pending.current=true;
  setError("");
  setBusy(true);
  setView({stamp:next,working:action,result:params.download?current.result:null,
    ...(params.download?{source:current.source,offset:current.offset}:{}),
    history:action===backupAction?current.history:null});
  return next;
}

async function dispatch(context,action,params) {
  const {request,project,scope,current,downloads,revision,setTopology,setView,setBusy,setError,pending}=context;
  const next=launch(context,action,params,current);
  const active=()=>revision.current===next;
  try {
    const reply=await request("lab-resources",{project:project.id,op:"r18-front",args:{...scope,action,...params}});
    if (!active()) return;
    if (reply?.ok===false) throw Error(reply.message || "请求未通过，请重新核对。");
    if (params.download) return await deliver(reply,current.result,downloads,active);
    if (action===backupAction) return await deliverBackup(reply,params,downloads,active);
    const ready=unpack(reply,context,action,params);
    setView({stamp:next,...ready});
    remember(ready,setTopology);
  } catch(err) {
    if (!active()) return;
    setError(err?.message || "操作未完成，请重新核对。");
    if (action===applyAction) setTopology(prev=>({...prev,evidence:null,impact:null}));
    if (action===reviewAction || (action===viewAction && current.history))
      setView({stamp:next,result:current.result,history:current.history});
  } finally {
    if (active()) {
      pending.current=false;
      setBusy(false);
      setView(prev=>({...prev,working:null}));
    }
  }
}

async function semanticControl(result,query,path,requestId,intent) {
  const response=await query("semantic-control",{resultId:result.id,path,requestId,...intent});
  matched(response,result);
  if (response.resultId!==result.id || response.path!==path || response.requestId!==requestId)
    throw Error("样本核对任务已切换。");
  return response.progress;
}

async function checkpoint(result,query,path,params) {
  const reply=await query("semantic-checkpoint",{resultId:result.id,path,...params});
  matched(reply,result);
  const valid=params.intent==="save" ? typeof reply.savedId==="string" &&
    /^[a-f0-9]{32}$/.test(reply.savedId) && reply.savedId!==params.expectedId : reply.savedId===null;
  if(reply.resultId!==result.id || reply.path!==path || !valid)
    throw Error("未核实本地记录的变更，请刷新进度。");
  return reply.savedId;
}

async function semantic(result,query,path,keys,temporary,requestId,point,restartId) {
  const recovery=point?(keys?{resumeId:point}:{discardId:point}):{};
  const response=await query("semantic",{resultId:result.id,path,keys,...(temporary?{temporaryIndex:true}:{}),
    ...(requestId?{requestId}:{}),...(restartId?{restartId}:recovery)});
  matched(response,result);
  const original=result.outputs.find(row=>row.path===path), table=response.table;
  if (requestId && requestId!==response.requestId)throw Error("样本核对任务已切换。");
  if (response.resultId!==result.id || table?.path!==path || (table.status!=="blocked" &&
      (original.beforeSha256!==table.beforeSha256 || original.afterSha256!==table.afterSha256)))
    throw Error("表格与所选重算记录不符。");
  return table;
}

function requestReview({request,project,scope,writable,revision,stamp,setTopology}) {
  return async (op,params)=>{
    if (stamp!==revision.current || (!writable && !["semantic","semantic-control","result"].includes(op)))
      throw Error("会话或权限已变化。");
    const args=op==="page" ? {...params,action:"render-pdf-pages"} :
      {...scope,...params,action:"workflow-recompute-"+op};
    const reply=await request("lab-resources",{project:project.id,op:"r18-front",args});
    if (stamp!==revision.current) throw Error("工作流已切换。");
    if (reply?.ok===false) {
      const error=Error(reply.message || "操作未完成，请重新核对。");
      if(op==="semantic")error.semanticRejected=true;
      throw error;
    }
    if (op.endsWith("-apply")) setTopology(prev=>({...prev,impact:null}));
    return reply;
  };
}

// Share the workflow's request generation and lock so ordinary actions cannot
// race an approval or deliver a late download into another session.
export function useRecompute({request,project,session,writable,workflow,graph,evidence,downloads,
                              revision,pending,busy,setBusy,setError,setTopology}) {
  const [view,setView]=React.useState(null);
  const current=view?.stamp===revision.current?view:{};
  const {plan,result,working}=current;
  const scope={chat:session?.id,workflowId:workflow?.id,workflowRevision:workflow?.workflowRevision};
  const valid=currentWorkflow(scope,workflow,graph);
  const canPreview=valid && writable && evidence?.status==="changed" && evidence.changedNodes.length>0;
  const last=graph?.lastRecompute;
  const head=graph?.lastVersion;
  const latestVersion=head?.workflowRevision && head.workflowRevision!==scope.workflowRevision ? {...head,status:"prior"} : head;
  const stamp=revision.current;
  function close() {
    if (pending.current || stamp!==revision.current) return;
    ++revision.current;
    setView(null);
    setError("");
  }
  function submit(action,params={}) {
    if (pending.current || stamp!==revision.current || !valid || !available(action,canPreview,writable)) return;
    return dispatch({request,project,scope,graph,evidence,current,downloads,revision,setTopology,setView,
                     setBusy,setError,pending},action,params);
  }
  if (!valid) return {};
  const query=requestReview({request,project,scope,writable,revision,stamp,setTopology});
  function openPublication(row) {
    if (pending.current || stamp!==revision.current || !writable) return;
    setView({stamp:++revision.current,publication:row});
    setError("");
  }
  if (current.publication && writable) {
    const row=current.publication;
    return {reviewing:true,panel:h(Publication,{key:row.id,row,FigureDiff,downloads,
      query:(op,params)=>query(op,{...params,versionId:row.id}),back:()=>submit(historyAction),
      renderPage:(pdfBase64,firstPage)=>query("page",{pdfBase64,firstPage,maxPages:1,dpi:120})})};
  }
  function cancel() {
    if (pending.current || stamp!==revision.current) return;
    setView({stamp:++revision.current,result,history:current.history});
    setError("");
  }
  if (current.source) return comparisonPanel({result,source:current.source,downloads,submit,busy,query,
    close:()=>submit(historyAction,{offset:current.offset})});
  return versionPanel({...current,submit,close,cancel,busy,writable,downloads,FigureDiff,openPublication}) ||
    actions({canPreview,plan,result,working,busy,last,submit,close,downloads,writable,latestVersion,query});
}

function actions({canPreview,plan,result,working,busy,last,submit,close,downloads,writable,latestVersion,query}) {
  if (plan && canPreview) {
    const approval={reviewId:plan.reviewId,nodes:plan.nodes.map(node=>node.id)};
    const run=paths=>submit(runAction,{approval:paths.length?{...approval,manualCorrections:paths}:approval});
    return {reviewing:true,panel:h(Review,{key:plan.reviewId,plan,cancel:close,run})};
  }
  if (result) return comparisonPanel({result,downloads,writable,latestVersion,submit,close,busy,query});
  if (working) return {panel:h("p",{role:"status"},working===runAction?"正在重算，请勿重复提交…":"正在核对成果记录…")};
  const pending=latestVersion?.status==="pending";
  const saved=identifier(last?.id), history=saved || identifier(latestVersion?.id);
  if (!canPreview && !history) return {};
  return {panel:h("div",{className:"flex flex-wrap gap-2"},
    pending && h("p",{role:"status",className:"text-destructive"},"写入中断，请先在成果版本中恢复原件。"),
    canPreview && !pending &&
      h(Button,{type:"button",size:"sm",disabled:busy,onClick:()=>submit(previewAction)},"预览选择性重算"),
    history && h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,onClick:()=>submit(historyAction)},"成果版本"),
    saved && h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,
      onClick:()=>submit(viewAction,{resultId:last.id})},"查看上次重算"))};
}

function canReplace(outputs) {
  return outputs.every(f=>hash(f.beforeSha256) && hash(f.afterSha256)) &&
    outputs.some(f=>f.beforeSha256!==f.afterSha256);
}

function comparisonPanel({result,downloads,writable,latestVersion,submit,close,busy,query,source}) {
  const download=typeof downloads?.enqueueExport==="function" &&
      (()=>submit(viewAction,{resultId:result.id,download:true,...(source?{versionId:source.versionId}:{})}));
  const adopt=!source && writable && canReplace(result.outputs) && latestVersion?.status!=="pending" &&
    (()=>submit(reviewAction,{intent:"adopt",sourceId:result.id}));
  return {reviewing:!!source,panel:h(Comparison,{result,download,adopt,close,busy,query,source,writable})};
}
