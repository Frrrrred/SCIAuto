import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const React=react(), h=React.createElement;
const identifier=value=>typeof value==="string" && /^[a-f0-9]{32}$/.test(value);
const hash=value=>typeof value==="string" && /^[a-f0-9]{64}$/.test(value);
const bytes=n=>Number.isSafeInteger(n) && n>=0;
const stamp=t=>new Date(t).toLocaleString("zh-CN");
export const viewAction="workflow-recompute-result";
export const historyAction="workflow-recompute-versions", backupAction="workflow-recompute-backup";
export const reviewAction="workflow-recompute-change-preview", applyAction="workflow-recompute-change";
const statuses={conflict:"原件冲突，未写入",done:"已完成",rolledBack:"写入失败，已回退",pending:"写入中断，待恢复",recovered:"已恢复原件"};
const matches=(row,scope)=>row?.workflowRevision===scope.workflowRevision && row?.workflowId===scope.workflowId;
const validFiles=files=>Array.isArray(files) && files.length>0 &&
  files.every(f=>typeof f?.path==="string" && f.path && hash(f.beforeSha256) && hash(f.afterSha256) &&
    bytes(f.beforeBytes) && bytes(f.afterBytes)) && new Set(files.map(f=>f.path)).size===files.length;

function validVersion(row,scope) {
  return matches(row,scope) && identifier(row.id) && identifier(row.sourceId) &&
    ["adopt","restore"].includes(row.intent) && Object.hasOwn(statuses,row.status) &&
    Number.isFinite(Date.parse(row.createdAt)) && validFiles(row.files);
}

function sameFiles(rows,expected,restore=false) {
  if (!Array.isArray(expected) || rows.length!==expected.length) return false;
  const files=new Map(expected.map(f=>[f.path,f]));
  return rows.every(f=>{
    const target=files.get(f.path);
    if (restore) return target?.beforeSha256===f.afterSha256;
    return target?.beforeSha256===f.beforeSha256 && target.afterSha256===f.afterSha256;
  });
}

function validStep(step, id) {
  if (step?.id!==id) return false;
  if (step.packageRevision!=null && (step.transport!=="host" || !hash(step.packageRevision))) return false;
  if (step.codeSha256==null) return step.transport==null && step.version==null;
  return hash(step.codeSha256) && (step.transport==null || step.transport==="host") &&
    (step.version==null || (typeof step.version==="string" && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(step.version)));
}

export function validSource({inputs,steps},nodes) {
  return Array.isArray(steps) && steps.length===nodes.length && steps.every((s,i)=>validStep(s,nodes[i])) &&
    inputs && !Array.isArray(inputs) && typeof inputs==="object" && Object.values(inputs).every(hash);
}

function sourceMatches(source, result, row) {
  if (!source || source.versionId!==row.id || source.resultId!==row.sourceId ||
      !validSource(source,result.nodes)) return false;
  const changed=result.outputs.filter(file=>file.beforeSha256!==file.afterSha256);
  return sameFiles(row.files,changed) && (row.papers || []).every(paper=>
    paper.damaged || !paper.archiveSha256 || paper.archiveSha256===result.archiveSha256);
}

export function fromVersion(reply,params,history) {
  const row=history?.versions.find(v=>v.id===params.versionId);
  if (!row || !matches(row,history) || row.intent!=="adopt" || row.status!=="done" ||
      !sourceMatches(reply.source,reply.result,row)) throw Error("成果版本与重算来源记录不符。");
  return {source:reply.source,offset:history.offset};
}

function validReview(row,scope,params,view) {
  if (!matches(row,scope) || !identifier(row.reviewId) || row.sourceId!==params.sourceId ||
      row.intent!==params.intent || !validFiles(row.files)) return false;
  if (row.intent==="adopt") {
    const expected=view.result?.outputs.filter(f=>f.beforeSha256!==f.afterSha256);
    return view.result?.id===row.sourceId && sameFiles(row.files,expected) && !row.recovery &&
      Array.isArray(row.updates?.figures) && Array.isArray(row.updates?.manuscripts);
  }
  const version=view.history?.versions.find(item=>item.id===row.sourceId);
  return !!version && (version.status==="pending")===row.recovery && sameFiles(row.files,version.files,true);
}

function validReceipt(row,scope,change) {
  if (!validVersion(row,scope) || !change) return false;
  if (change.recovery) return row.id===change.sourceId && row.status==="recovered";
  return row.status==="done" && row.intent===change.intent && row.sourceId===change.sourceId &&
    sameFiles(row.files,change.files);
}

export function versionView(reply,scope,action,params,view) {
  if (action===historyAction && matches(reply,scope) && Array.isArray(reply.versions) &&
      reply.versions.every(row=>hash(row?.workflowRevision) && validVersion(row,{...scope,workflowRevision:row.workflowRevision})))
    return {history:{...reply,offset:params.offset || 0}};
  if (action===reviewAction && validReview(reply?.change,scope,params,view))
    return {change:reply.change,result:view.result,history:view.history};
  if (action===applyAction && validReceipt(reply?.version,scope,view.change))
    return {receipt:reply.version};
  throw Error("成果版本与所选文件不符，请重新核对版本记录。");
}

function Updates({data,figures,FigureDiff}) {
  const plots=new Map(figures.map(row=>[row.id,row]));
  return h("div",{className:"space-y-2 border-t pt-2"},
    h("strong",null,"图件与论文附件更新预览"),
    data.figures.map(row=>{
      const figure=plots.get(row.id);
      return h("div",{key:row.id,className:"space-y-1"},
        h("p",null,row.path+" · "+row.notice),
        figure && h(FigureDiff,{figure}));
    }),
    data.manuscripts.map(doc=>h("div",{key:doc.kind},
      h("strong",null,(doc.kind==="typ"?"Typst":"LaTeX")+" v"+doc.rev),
      doc.attachments.map(a=>h("p",{key:a.name},a.name+(a.id?" · 图 "+a.id.slice(0,8):"")+" · "+a.notice)))),
    !data.partial && !data.manuscripts.length && h("p",null,"未匹配到已保存稿件中的相关 SVG 附件。"),
    data.partial && h("p",{role:"status"},"部分图件或附件无法核对，请手动复查。"),
    h("p",{className:"text-muted-foreground"},"仅核对本会话最新保存稿件的附件。正文引用、未保存编辑与 PDF 需另行检查。"));
}

function FileRow({row}) {
  return h("details",{className:"min-w-0 break-all"},
    h("summary",{className:"cursor-pointer"},row.path+"　"+row.beforeBytes.toLocaleString("zh-CN")+" → "+
      row.afterBytes.toLocaleString("zh-CN")+" 字节"),
    h("p",null,"写入前 SHA-256　"+row.beforeSha256),h("p",null,"写入后 SHA-256　"+row.afterSha256));
}

function Review({change,result,submit,cancel,FigureDiff}) {
  const panel=React.useRef(null);
  React.useLayoutEffect(()=>{panel.current?.scrollIntoView?.({block:"start"});},[]);
  const {intent,sourceId,recovery,files,reviewId}=change;
  const adopt=intent==="adopt";
  const corrections=adopt && result.outputs.filter(o=>o.manualCorrection===true && files.some(f=>f.path===o.path));
  const apply=()=>submit(applyAction,{intent,sourceId,approval:{reviewId,paths:files.map(f=>f.path)}});
  return h("section",{ref:panel,"aria-label":"成果变更确认",className:"min-w-0 space-y-2 rounded-xl border p-3 break-words"},
    h("strong",null,(adopt?"采用重算结果":recovery?"恢复中断前原件":"恢复历史备份")+" · "+files.length+" 个文件"),
    h("p",null,"来源 "+sourceId.slice(0,8)+(adopt?" · "+stamp(result.createdAt):"")),
    files.map(row=>h(FileRow,{key:row.path,row})),
    adopt && corrections.length>0 && h("p",{role:"status",className:"text-destructive"},
      "将备份并替换人工修正文件　"+corrections.map(o=>o.path).join("、")),
    adopt && h(Updates,{data:change.updates,figures:result.comparison.figures,FigureDiff}),
    h("p",null,recovery?"按中断前已保存的备份恢复整批文件。":"先将当前文件备份到本工程，再整批写入。可从成果版本恢复。"),
    h("p",null,"只更改上列工作文件，图件、稿件和原始执行回执保持不变。"+
      (adopt?"请核对结果后再采用。":"历史数据可能与当前输入不匹配，恢复后需重新核对。")),
    h("div",{className:"flex flex-wrap justify-end gap-2"},
      h(Button,{type:"button",size:"sm",variant:"outline",onClick:cancel},"取消"),
      h(Button,{type:"button",size:"sm",onClick:apply},adopt?"备份并确认采用":"确认恢复原件")));
}

function linkedPaper(paper,sourceId) {
  if (!paper || paper.damaged || !hash(paper.sha256)) return false;
  const legacy=paper.resultId==null && paper.archiveSha256==null;
  if (!legacy && (paper.resultId!==sourceId || !hash(paper.archiveSha256))) return false;
  return Array.isArray(paper.figures) && paper.figures.every(f=>identifier(f?.id) && identifier(f.version));
}

function reviewedFiles(row) {
  if (row.papers==null) return row.reviewed;
  return row.reviewed?.filter(file=>row.papers.some(p=>linkedPaper(p,row.sourceId) &&
    p.kind===file.kind && p.rev===file.rev && p.sha256===file.sha256));
}

function PaperSource({paper,sourceId}) {
  const label=(paper.kind==="typ"?"Typst":"LaTeX")+" v"+paper.rev;
  if (!linkedPaper(paper,sourceId)) return h("p",{role:"alert"},label+" 来源记录异常，暂停下载。");
  return h("div",{className:"space-y-1 border-t pt-1"},
    h("strong",{title:paper.sha256},label+" · PDF "+paper.sha256.slice(0,12)),
    paper.archiveSha256 && h("p",{title:paper.archiveSha256},"对比包 "+paper.archiveSha256.slice(0,12)),
    paper.figures.map((f,i)=>h("p",{key:i,title:f.sha256},
      (f.path?f.path+" → ":"")+"图 "+f.id.slice(0,8)+" · "+f.version.slice(0,8)+" → "+f.target)),
    !!paper.bindings?.length && h("details",null,
      h("summary",{className:"cursor-pointer"},"人工关联 "+paper.bindings.length+" 处"),
      paper.bindings.map((b,i)=>h("p",{key:i,title:b.dataSha256},
        b.file+" · "+b.line+" 行 "+b.column+" 列　"+b.metric+"　稿中 "+b.literal+
        " · 新值 "+b.after+" · "+b.path+" → 图 "+b.adoptedId.slice(0,8)))),
    paper.claimCount!=null && h("p",null,(paper.checked?"已核对 ":"数值候选 ")+paper.claimCount+
      " 条"+(paper.partial?" · 源文件未完整扫描":"")));
}

function Sources({row}) {
  if (!row.charts?.length && !row.papers?.length) return null;
  return h("details",{className:"space-y-1 rounded-lg border p-2 break-words"},
    h("summary",{className:"cursor-pointer"},"成果来源 · "+(row.charts?.length||0)+" 张新图 · "+
      (row.papers?.length||0)+" 份审阅稿"),
    h("p",{className:"text-muted-foreground"},"这里展示采用时的版本。原始数据变化后请重新核对。"),
    row.charts?.map(f=>h("p",{key:f.id,title:f.sha256},"原图 "+f.original.slice(0,8)+
      " → 新图 "+f.id.slice(0,8)+" · 版本 "+f.version.slice(0,8))),
    row.papers?.map(paper=>h(PaperSource,{key:paper.kind+paper.rev,paper,sourceId:row.sourceId})));
}

function History({history,submit,close,busy,writable,downloads,openPublication}) {
  const {versions,more,offset}=history;
  const pending=versions.find(row=>row.status==="pending" && matches(row,history));
  const button=(text,fn)=>h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,onClick:fn},text);
  return h("section",{"aria-label":"成果版本",className:"space-y-2 min-w-0 rounded-xl border p-3 break-words"},
    h("strong",null,"成果版本 · 写入前备份"),
    h("p",null,"恢复会使用所选操作之前的文件。备份随会话永久删除，请妥善保管下载的原件。"),
    !versions.length && h("p",null,"尚未采用过此流程的成果。"),
    versions.map(row=>h("article",{key:row.id,className:"space-y-1 border-t pt-2"},
      h("strong",null,stamp(row.createdAt)+" · "+(row.intent==="adopt"?"采用":"恢复")+" · "+statuses[row.status]),
      h("p",{title:row.id},"备份 "+row.id.slice(0,8)+"　来源 "+row.sourceId.slice(0,8)),
      !matches(row,history) && h("p",null,"旧流程版本，仅可下载备份。"),
      row.files.map(file=>h(FileRow,{key:file.path,row:file})),
      h(Sources,{row}),
      h("div",{className:"flex flex-wrap gap-2"},
        matches(row,history) && row.status==="done" && row.intent==="adopt" &&
          button("查看来源对比",()=>submit(viewAction,{resultId:row.sourceId,versionId:row.id})),
        writable && matches(row,history) && !pending && row.status==="done" && row.intent==="adopt" &&
          button("图件与论文",()=>openPublication(row)),
        writable && matches(row,history) && (!pending || pending===row) && ["done","pending"].includes(row.status) &&
          button("预览恢复",()=>submit(reviewAction,{intent:"restore",sourceId:row.id})),
        downloads?.enqueueExport && reviewedFiles(row)?.map(reviewed=>h(Button,{
          key:reviewed.kind+reviewed.rev,type:"button",size:"sm",variant:"outline",disabled:busy,
          onClick:()=>submit(backupAction,{versionId:row.id,reviewed})},
          "下载审阅稿 "+(reviewed.kind==="typ"?"Typst":"LaTeX")+" v"+reviewed.rev)),
        downloads?.enqueueExport && button("下载原件备份",()=>submit(backupAction,{versionId:row.id}))))),
    h("div",{className:"flex flex-wrap gap-2"},
      offset>0 && button("上一页",()=>submit(historyAction,{offset:Math.max(0,offset-20)})),
      more && !pending && button("下一页",()=>submit(historyAction,{offset:offset+versions.length})),
      button("关闭版本",close)));
}

export function versionPanel(props) {
  const {change,receipt,history,submit}=props;
  if (change) return {reviewing:true,panel:h(Review,props)};
  if (history) return {panel:h(History,props)};
  if (receipt) return {panel:h("div",{className:"space-y-2 rounded-xl border p-3"},
    h("p",{role:"status"},(receipt.status==="recovered" || receipt.intent==="restore"?"已恢复":"已采用")+
      " · "+receipt.files.length+" 个文件。图件、稿件和原始执行回执未改动，请重新核对关联成果。"),
    h("div",{className:"flex flex-wrap gap-2"},
      props.writable && receipt.intent==="adopt" && receipt.status==="done" &&
        h(Button,{type:"button",size:"sm",onClick:()=>props.openPublication(receipt)},"图件与论文"),
      h(Button,{type:"button",size:"sm",onClick:()=>submit(historyAction)},"成果版本"),
      h(Button,{type:"button",size:"sm",variant:"outline",onClick:props.close},"完成")))};
}
