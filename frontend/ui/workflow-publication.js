import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { decode,digest } from "./figure-package.js";

const React=react(),h=React.createElement;
const id=v=>typeof v==="string" && /^[a-f0-9]{32}$/.test(v);
const sha=v=>typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const engine=kind=>kind==="typ"?"Typst":"LaTeX";
const mismatch="预览内容与所选版本不符，请重新核对。";
const matches=(data,row)=>data?.workflowId===row.workflowId && data.workflowRevision===row.workflowRevision &&
  data.versionId===row.id;

async function verifiedChart(chart) {
  if (!id(chart?.id) || !id(chart.version)) return false;
  for (const side of ["old","new"]) {
    const svg=chart[side+"Svg"];
    if (svg && await digest(decode(svg))!==chart[side+"Sha256"]) return false;
  }
  if (chart.adopted)
    return id(chart.adopted.id) && id(chart.adopted.version) && chart.adopted.sha256===chart.newSha256;
  if (!chart.reviewId) return true;
  return id(chart.reviewId) && chart.newSvg && chart.oldSvg && ["update","edited"].includes(chart.status);
}

async function publication(query,row) {
  const {publication:data}=await query("publication");
  if (!matches(data,row) || data.resultId!==row.sourceId || !Array.isArray(data.figures) ||
      !Array.isArray(data.manuscripts)) throw Error(mismatch);
  for(const chart of data.figures) if(!await verifiedChart(chart))throw Error(mismatch);
  return data;
}

function eligible(link,charts) {
  const chart=charts.find(f=>f.id===link.id);
  return link.status==="update" && chart?.status==="update" && chart.adopted && link.sha256===chart.oldSha256;
}

function matchesChange(change,doc,charts) {
  const link=doc.attachments.find(a=>a.name===change.name);
  if(!link || !eligible(link,charts))return false;
  const chart=charts.find(f=>f.id===link.id);
  return change.figureId===chart.adopted.id && change.version===chart.adopted.version &&
    change.oldSha256===link.sha256 && change.newSha256===chart.newSha256;
}

function matchesSource(update,charts) {
  const chart=charts.find(f=>f.id===update.originalId);
  return chart?.adopted?.id===update.figureId && chart.version===update.originalVersion &&
    chart.path===update.dataPath && sha(update.dataSha256) && chart.adopted.source===update.dataSha256;
}

function matchesClaim(hit,files,selected) {
  const chart=selected.get(hit?.figureId);
  return !!chart && chart.path===hit.path && files.includes(hit.file) && Number.isSafeInteger(hit.line) && hit.line>0 &&
    chart.stats?.some(s=>s.name===hit.metric && String(s.before)===hit.before && String(s.after)===hit.after);
}

function validReport(report) {
  return Array.isArray(report?.hits) && Array.isArray(report.files) && typeof report.partial==="boolean" &&
    Number.isSafeInteger(report.count) && report.count>=report.hits.length &&
    report.truncated===(report.count>report.hits.length);
}

function checkClaims(preview,data) {
  if (!("archiveSha256" in data) && !("claims" in preview) && !("archiveSha256" in preview)) return;
  if (!sha(data.archiveSha256) || preview.archiveSha256!==data.archiveSha256 || preview.resultId!==data.resultId ||
      !preview.updates.every(u=>matchesSource(u,data.figures))) throw Error(mismatch);
  const selected=new Map(data.figures.filter(f=>preview.updates.some(u=>u.originalId===f.id)).map(f=>[f.id,f]));
  const report=preview.claims;
  if (!validReport(report) ||
      !report.hits.every(hit=>matchesClaim(hit,report.files,selected))) throw Error(mismatch);
}

async function checkedPreview(preview,row,doc,names,data) {
  if (!matches(preview,row) || preview.kind!==doc.kind || preview.rev!==doc.rev ||
      !id(preview.reviewId) || !sha(preview.snapshotSha256) || !sha(preview.pdfSha256)) throw Error(mismatch);
  const updates=preview.updates;
  if (!Array.isArray(updates) || JSON.stringify(names)!==JSON.stringify(preview.names) ||
      JSON.stringify(names)!==JSON.stringify(updates.map(u=>u.name)) ||
      !updates.every(u=>matchesChange(u,doc,data.figures))) throw Error(mismatch);
  checkClaims(preview,data);
  const bytes=decode(preview.pdf);
  if(String.fromCharCode(...bytes.slice(0,5))!=="%PDF-" || await digest(bytes)!==preview.pdfSha256)
    throw Error("PDF 校验未通过，请重新编译。");
  return preview;
}

function button(title,fn,busy,primary=false) {
  return h(Button,{type:"button",size:"sm",variant:primary?"default":"outline",disabled:busy,onClick:fn},title);
}

function Paper({doc,charts,busy,compile}) {
  const [omitted,setOmitted]=React.useState([]);
  const ready=doc.attachments.filter(a=>eligible(a,charts));
  const names=ready.map(a=>a.name).filter(name=>!omitted.includes(name));
  const toggle=name=>setOmitted(prev=>prev.includes(name)?prev.filter(v=>v!==name):[...prev,name]);
  return h("article",{className:"space-y-2 border-t pt-2"},
    h("strong",null,engine(doc.kind)+" v"+doc.rev+" · 已保存稿件"),
    doc.attachments.map(link=>h("label",{key:link.name,className:"flex items-start gap-2"},
      eligible(link,charts) && h("input",{type:"checkbox",checked:names.includes(link.name),disabled:busy,
        "aria-label":"更新 "+link.name,onChange:()=>toggle(link.name)}),
      h("span",null,link.name+" · "+(link.status==="update" && !eligible(link,charts)?"请先采用新图":link.notice)))),
    ready.length>0 && h("div",{className:"flex flex-wrap items-center gap-2"},
      button("编译整篇预览",()=>compile(doc,names),busy || !names.length,true),
      h("span",null,"已选 "+names.length+" 份附件")) );
}

function PageViewer({pdf,renderPage}) {
  const [page,setPage]=React.useState(null), [loading,setLoading]=React.useState(false);
  const [error,setError]=React.useState("");
  async function show(index){
    if (loading) return;
    setLoading(true);setError("");
    try {
      const data=await renderPage(pdf,index);
      if (!data?.pages?.[0] || data.pages.length!==1 || (data.pageCount!=null && data.pageCount<index))
        throw Error("此页无法显示，请下载完整 PDF 核对。");
      setPage({index,total:data.pageCount,image:data.pages[0]});
    } catch(err){setError(err.message || "请下载完整 PDF 核对。");}
    finally{setLoading(false);}
  }
  return h("div",{className:"space-y-2"},
    !page && h("object",{"data-inline-pdf-viewer":"true",type:"application/pdf",data:"data:application/pdf;base64,"+pdf,
      "aria-label":"候选稿整篇 PDF",className:"sciauto-inline-pdf-frame",style:{width:"100%",height:"min(60vh,640px)"}},
      "此窗口无法直接显示 PDF，可按页查看或下载。"),
    page && h("img",{src:"data:image/png;base64,"+page.image,alt:"审阅稿第 "+page.index+" 页",
      style:{display:"block",width:"100%",height:"auto"}}),
    page ? h("div",{className:"flex items-center flex-wrap gap-2"},
      button("上一页",()=>show(page.index-1),loading || page.index===1),
      h("span",null,"第 "+page.index+" 页"+(page.total?"，共 "+page.total+" 页":"，总页数未知")),
      button("下一页",()=>show(page.index+1),loading || page.index===page.total),
      button("返回 PDF",()=>{setPage(null);setError("");},loading)):
      button("按页查看",()=>show(1),loading),
    loading && h("p",{role:"status"},"正在显示页面…"),
    error && h("p",{role:"alert"},error));
}

const labels={slope:"斜率",intercept:"截距",sse:"残差平方和",r2:"R²",n:"样本量",mean:"均值",sd:"标准差"};
const locationLabels={body:"正文",caption:"图注",table:"表格"};

function ClaimRow({item,selected,select,busy}) {
  const metric=labels[item.metric] || item.metric;
  return h("li",{className:"border-t pt-1 break-words"},
    h("p",null,item.file+" · 第 "+item.line+" 行"+(item.column?" 第 "+item.column+" 列":"")+" · "+locationLabels[item.where]),
    h("p",{className:"tabular-nums"},metric+"　稿中 "+item.literal+"　原值 "+item.before+" → 新值 "+item.after),
    h("p",{className:"text-muted-foreground"},item.path+" · 原图 "+item.figureId.slice(0,8)+
      (item.ambiguous?" · 来源不唯一，需逐项核对":"")),
    item.column && h(Button,{type:"button",size:"sm",variant:"outline","aria-pressed":selected,
      onClick:select,disabled:busy},selected?"已关联 · 取消":"关联此来源"));
}

function toggleSource(hits,bindings,index) {
  const target=hits[index];
  const other=bindings.filter(i=>{
    const item=hits[i];
    return item.file!==target.file || item.line!==target.line || item.column!==target.column;
  });
  return bindings.includes(index)?other:[...other,index];
}

function Claims({report,checked,check,busy,bindings,bind}) {
  const [limit,setLimit]=React.useState(4);
  if (!report) return null;
  const needsReview=report.count>0 || report.partial;
  function choose(index) {
    bind(toggleSource(report.hits,bindings,index));
    check(false);
  }
  return h("section",{"aria-label":"论文数值核对",className:"space-y-1.5 rounded-lg border p-2"},
    h("strong",null,"论文数值核对 · "+report.count+" 条候选关联"),
    h("p",{className:"text-muted-foreground"},"核对了 "+report.files.length+
      " 份源文件。仅提示指标名和旧值相符的位置，未自动改写。请另查舍入值、公式和未标注指标。"),
    report.partial && h("p",{role:"alert"},"部分文件超出扫描范围，未完整核对。"),
    report.hits.length>0 && h("p",null,"已关联 "+bindings.length+" 处。只选能确认的来源，不确定可留空。关联不修改原文。"),
    report.hits.length>0 && h("ul",{className:"space-y-1 max-h-64 overflow-auto"},
      report.hits.slice(0,limit).map((item,i)=>h(ClaimRow,{item,key:i,busy,selected:bindings.includes(i),select:()=>choose(i)}))),
    report.hits.length>limit && button("展开更多位置",()=>setLimit(report.hits.length),busy),
    report.truncated && h("p",null,"仅展示前 "+report.hits.length+" 条，其他位置请在原稿中核对。"),
    needsReview && h(Button,{type:"button",size:"sm",variant:"outline","aria-pressed":checked,
      onClick:()=>check(!checked),disabled:busy},checked?"已核对数值与来源 ✓":"已核对数值与来源"));
}

function Preview({preview,save,cancel,busy,downloads,renderPage}) {
  const [checked,check]=React.useState(false), [bindings,bind]=React.useState([]);
  const needsReview=!!(preview.claims?.count || preview.claims?.partial);
  const [downloadError,setDownloadError]=React.useState("");
  function download(){
    try {
      const queued=downloads.enqueueExport("preview-"+preview.kind+"-v"+(preview.rev+1)+".pdf",
        new Blob([decode(preview.pdf)],{type:"application/pdf"}),"application/pdf");
      setDownloadError(queued?"":"预览稿未加入下载队列，请检查下载任务。");
    } catch {setDownloadError("预览稿未加入下载队列，请重试。");}
  }
  return h("section",{"aria-label":"整篇论文编译预览",className:"space-y-2 min-w-0"},
    h("strong",null,engine(preview.kind)+" v"+preview.rev+" → v"+(preview.rev+1)+" · 整篇预览"),
    preview.updates.map(u=>h("p",{key:u.name},u.name+(u.name===u.target?"":" → "+u.target)+" · 图 "+u.figureId.slice(0,8))),
    h("p",null,(preview.sourceChanged?"已调整工作台插入的图片文件名。":"正文源文件未改。")+
      "请核对图注、统计结论和版面，未自动修订正文数值。"),
    h(Claims,{report:preview.claims,checked,check,busy,bindings,bind}),
    h(PageViewer,{pdf:preview.pdf,renderPage}),
    downloadError && h("p",{role:"alert"},downloadError),
    h("p",{className:"text-muted-foreground",title:preview.pdfSha256},preview.engine+" · PDF "+preview.pdfSha256.slice(0,12)),
    h("div",{className:"flex flex-wrap gap-2"},
      button("放弃预览",cancel,busy),
      downloads?.enqueueExport && button("下载预览 PDF",download,busy),
      button("确认保存新稿",()=>{if(!needsReview || checked)save(checked,bindings);},busy || (needsReview && !checked),true)));
}

function Chart({chart,FigureDiff,selected,setSelected,adopt,busy}) {
  const figure={...chart,stats:chart.stats || [],edited:chart.status==="edited"};
  return h("article",{className:"space-y-1.5"},
    h(FigureDiff,{figure}),
    chart.adopted && h("p",{role:"status"},"已采用新图 "+chart.adopted.id.slice(0,8)+" · 原图保留"),
    chart.reviewId && !chart.adopted && (selected===chart.id ?
      h("div",{className:"flex flex-wrap items-center gap-2"},
        h("p",null,"新图将独立存入图库，保留原图及编辑历史。"),
        button("取消采用",()=>setSelected(null),busy),
        button("确认采用新图",()=>adopt(chart),busy,true)):
      button("采用为独立新图",()=>setSelected(chart.id),busy)));
}

function LinkedWork({data,FigureDiff,selected,setSelected,adopt,busy,compile}) {
  return h("div",{className:"space-y-2"},
    h("p",null,"新图另存。只更新你选中的已保存稿件附件，未保存的编辑不参与编译。"),
    data.figures.map(chart=>h(Chart,{key:chart.id,chart,FigureDiff,selected,setSelected,adopt,busy})),
    !data.figures.length && h("p",null,"本次采用未关联可更新的图件。"),
    data.partial && h("p",{role:"status"},"部分图件或附件无法核对，请手动复查。"),
    data.manuscripts.map(doc=>h(Paper,{key:doc.kind+doc.rev,doc,charts:data.figures,busy:busy || !!selected,compile})),
    !data.partial && !data.manuscripts.length && h("p",null,"没有匹配的已保存稿件附件。"));
}

function usePublication(row,query) {
  const [data,setData]=React.useState(null), [preview,setPreview]=React.useState(null);
  const [working,setWorking]=React.useState(""), [error,setError]=React.useState("");
  const [selected,setSelected]=React.useState(null), [saved,setSaved]=React.useState(null);
  const lock=React.useRef(false), live=React.useRef(true);
  async function perform(label,fn){
    if(lock.current || !live.current)return;
    lock.current=true;setWorking(label);setError("");
    try {await fn();}
    catch(e){if(live.current)setError(e?.message || "操作失败，请重新核对。");}
    finally{lock.current=false;if(live.current)setWorking("");}
  }
  async function refresh(){
    const next=await publication(query,row);
    if(live.current){setData(next);setSelected(null);setPreview(null);setSaved(null);}
  }
  const load=()=>perform("正在核对图件与稿件…",refresh);
  React.useEffect(()=>{live.current=true;load();return ()=>{live.current=false;};},[]);
  const adopt=chart=>perform("正在保存独立图件…",async()=>{
    const reply=await query("figure-apply",{figureId:chart.id,reviewId:chart.reviewId});
    if(reply?.versionId!==row.id || reply.figureId!==chart.id || reply.figure?.sha256!==chart.newSha256)
      throw Error(mismatch);
    setSelected(null);setData(null);
    await refresh();
  });
  const compile=(doc,names)=>perform("正在编译整篇稿件，原稿保持不变…",async()=>{
    const {preview:pdf}=await query("paper-preview",{kind:doc.kind,rev:doc.rev,names});
    const reviewed=await checkedPreview(pdf,row,doc,names,data);
    if(live.current)setPreview(reviewed);
  });
  const save=(checked,bindings)=>perform("正在保存已审阅稿件…",async()=>{
    const {kind,rev,names,pdfSha256,reviewId}=preview;
    setPreview(null);
    const {saved:out}=await query("paper-apply",{kind,rev,names,pdfSha256,reviewId,...(checked?{claimsChecked:true}:{}),
      ...(bindings.length?{claimBindings:bindings}:{})});
    if(out?.versionId!==row.id || out.kind!==kind || out.rev!==rev+1 || out.pdfSha256!==pdfSha256)throw Error(mismatch);
    setSaved(out);setData(null);
  });
  return {working,error,load,adopt,compile,save,preview,setPreview,selected,setSelected,saved,data};
}

export function Publication({row,query,back,FigureDiff,downloads,renderPage}) {
  const {working,error,load,adopt,compile,save,preview,setPreview,selected,setSelected,saved,data}=usePublication(row,query);
  const busy=!!working;
  return h("section",{"aria-label":"图件与论文",className:"space-y-2 rounded-xl border p-3 min-w-0 break-words"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("strong",null,"图件与论文 · "+row.id.slice(0,8)),button("返回版本",back,busy)),
    working && h("p",{role:"status"},working),
    error && h("p",{role:"alert",className:"text-destructive"},error),
    saved && h("p",{role:"status"},"已保存 "+engine(saved.kind)+" v"+saved.rev+" 及审阅过的 PDF。旧版本仍可查阅。"),
    preview && h(Preview,{preview,save,busy,downloads,renderPage,cancel:()=>setPreview(null)}),
    !preview && data && h(LinkedWork,{data,FigureDiff,selected,setSelected,adopt,busy,compile}),
    !preview && (error || saved) && button("重新核对图件",load,busy));
}
