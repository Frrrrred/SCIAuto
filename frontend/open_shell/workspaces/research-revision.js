// Only server-verified positions may be selected. A preview never edits the current manuscript.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { decode, digest } from "../../ui/figure-package.js";
import { PdfComparison } from "./research-pdf-compare.js";

const React=react(),h=React.createElement;
const row="flex flex-wrap items-center gap-2",muted="text-muted-foreground";
const fields=["kind","rev","versionId","resultId","workflowId","workflowRevision"];
const sha=v=>typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const id=v=>typeof v==="string" && /^[a-f0-9]{32}$/.test(v);
const positive=n=>Number.isSafeInteger(n) && n>0;
const matches=(v,doc)=>v && fields.every(k=>v[k]===doc[k]) && sha(v.snapshotSha256);
const position=v=>v.file+" · 第 "+v.line+" 行 "+v.column+" 列";
const labels={options:"正在核验修订来源…",preview:"正在编译整篇候选稿…",apply:"正在保存新版本…"};
const mismatch="修订位置、内容或来源与所选稿件不符，请重新核对。";
const button=(text,click,disabled,primary=false,pressed)=>h(Button,{type:"button",size:"sm",
  variant:primary?"default":"outline",disabled,onClick:click,"aria-pressed":pressed},text);

function validSource(item,doc) {
  const keys=["kind","rev","versionId","resultId"];
  return keys.every(k=>item[k]===doc[k]) && sha(item.dataSha256) && item.context.includes(item.literal);
}

function validItem(item,index) {
  const words=[item.file,item.metric,item.literal,item.after,item.path,item.context];
  const inputs=item.inputs;
  return item.index===index && [item.line,item.column].every(positive) && id(item.figureId) &&
    words.every(s=>typeof s==="string" && !!s) && typeof item.corrected==="boolean" &&
    inputs && typeof inputs==="object" && !Array.isArray(inputs) && Object.values(inputs).every(sha);
}

function undoable(item) {
  return item?.corrected && typeof item.original==="string";
}

function validUndo({items,undoRev,undoIndices=[]},rev) {
  if (!Array.isArray(undoIndices)) return false;
  if (undoRev==null) return !undoIndices.length;
  return positive(undoRev) && undoRev<rev && undoIndices.length>0 &&
    undoIndices.every((n,i)=>Number.isSafeInteger(n) && (!i || n>undoIndices[i-1]) &&
      undoable(items[n]));
}

function verifyOptions(data,doc) {
  if (!matches(data,doc) || !sha(data.beforePdfSha256) || !Array.isArray(data.items) ||
      !data.items.every(validItem) || !data.items.every(item=>validSource(item,doc)) ||
      !validUndo(data,doc.rev)) throw Error(mismatch);
  const keys=data.items.map(item=>JSON.stringify([item.file,item.line,item.column]));
  if (new Set(keys).size!==keys.length) throw Error(mismatch);
  return data;
}

function exactChange(change,item,undo) {
  return change.file===item.file && change.line===item.line && change.column===item.column &&
    change.before===item.literal && change.after===(undo?item.original:item.after);
}

function checkSelection(view,choice,options) {
  const undo=choice.mode==="undo",selected=undo?options.undoIndices:choice.indices;
  if (view.mode!==choice.mode || JSON.stringify(view.indices)!==JSON.stringify(choice.indices) ||
      !Array.isArray(view.changes) || view.changes.length!==selected.length ||
      !view.changes.every((c,i)=>exactChange(c,options.items[selected[i]],undo))) throw Error(mismatch);
}

async function verifyPdf(pdf,hash) {
  const bytes=decode(pdf);
  if (String.fromCharCode(...bytes.slice(0,5))!=="%PDF-" || await digest(bytes)!==hash)
    throw Error("PDF 摘要核验失败，请重新编译。");
}

async function verifyPreview(view,choice,options) {
  if (!matches(view,options) || !id(view.reviewId) || view.beforePdfSha256!==options.beforePdfSha256 ||
      view.snapshotSha256===options.snapshotSha256)
    throw Error(mismatch);
  checkSelection(view,choice,options);
  await verifyPdf(view.beforePdf,view.beforePdfSha256);
  await verifyPdf(view.pdf,view.pdfSha256);
  return {view,choice};
}

function verifySaved(result,preview) {
  if (result?.kind!==preview.kind || result.rev!==preview.rev+1 || result.versionId!==preview.versionId ||
      result.pdfSha256!==preview.pdfSha256) throw Error("保存回执不符，请返回科研成果核实稿件版本。");
  return result;
}

function Item({item,selected,toggle,busy}) {
  return h("li",{className:"border-t pt-2 space-y-1 break-words"},
    h("strong",null,position(item)+" · "+item.metric),
    h("p",{className:"whitespace-pre-wrap font-mono"},item.context),
    h("p",{className:muted,title:item.dataSha256},item.path+" · "+item.dataSha256.slice(0,12)+" · 图 "+item.figureId.slice(0,8)),
    Object.entries(item.inputs).map(([path,hash])=>h("p",{key:path,title:hash,className:muted},
      "输入 "+path+" · "+hash.slice(0,12))),
    h("div",{className:row},
      h("span",null,"稿中 "+item.literal+" · 采用时 "+item.after),
      item.corrected?h("span",{className:muted},"已修订"):
        item.manualReason?h("span",{className:muted},item.manualReason):
        button(selected?"取消选择":"选择修订",toggle,busy,false,selected)));
}

function Selection({options,busy,preview}) {
  const [chosen,setChosen]=React.useState([]);
  const selected=options.items.filter(item=>chosen.includes(item.index)).map(item=>item.index);
  const toggle=n=>setChosen(list=>list.includes(n)?list.filter(i=>i!==n):[...list,n]);
  return h("div",{className:"space-y-2"},
    h("p",{className:muted},"仅选择需要替换的数字。请核对指标、单位、有效位数和上下文，文字结论需另行审阅。"),
    h("ul",{className:"max-h-96 overflow-auto space-y-2"},options.items.map(item=>h(Item,{key:item.index,item,busy,
      selected:chosen.includes(item.index),toggle:()=>toggle(item.index)}))),
    h("div",{className:row},
      button("编译修订预览",()=>preview("correct",selected),busy || !selected.length,true),
      h("span",null,"已选 "+selected.length+" 处")),
    options.undoRev && h("div",{className:row},
      button("预览撤销上次修订",()=>preview("undo",[]),busy || !!selected.length),
      h("span",{className:muted},"还原 v"+options.undoRev+" 的数值，另存新版本。请先清空选择。")));
}

function CandidateDownload({view,downloads,busy}) {
  const [error,setError]=React.useState("");
  function download() {
    try {
      const blob=new Blob([decode(view.pdf)],{type:"application/pdf"});
      const ok=downloads.enqueueExport("revision-"+view.kind+"-v"+(view.rev+1)+".pdf",blob,"application/pdf");
      setError(ok?"":"候选稿未加入下载队列。");
    } catch {setError("下载失败，请重试。");}
  }
  return h(React.Fragment,null,
    button("下载候选 PDF",download,busy),error && h("p",{role:"alert"},error));
}

function Candidate({view,renderPage,downloads,save,cancel,busy}) {
  const [confirmed,check]=React.useState(false);
  return h("section",{"aria-label":"论文修订预览",className:"space-y-2"},
    h("p",null,"v"+view.rev+" → v"+(view.rev+1)+" · "+view.changes.length+" 处变更 · 原稿保留"),
    view.changes.map((c,i)=>h("p",{key:i},position(c)+"　"+c.before+" → "+c.after)),
    h("object",{"data-inline-pdf-viewer":"true",type:"application/pdf",data:"data:application/pdf;base64,"+view.pdf,
      "aria-label":"候选稿整篇 PDF",className:"sciauto-inline-pdf-frame",style:{width:"100%",height:"min(54vh,600px)"}},
      "无法直接显示 PDF，请按页核对或下载。"),
    h("p",{className:muted,title:view.pdfSha256},(view.engine || "整篇编译")+" · PDF "+view.pdfSha256.slice(0,12)),
    h(PdfComparison,{before:view.beforePdf,after:view.pdf,renderPage}),
    h("div",{className:row},button("放弃预览",cancel,busy),
      downloads?.enqueueExport && h(CandidateDownload,{view,downloads,busy})),
    h("div",{className:row},
      button(confirmed?"已核对修订与版面 ✓":"已核对修订与版面",()=>check(!confirmed),busy,false,confirmed),
      button(view.mode==="undo"?"确认保存撤销稿":"确认保存修订稿",()=>{if(confirmed)save();},busy || !confirmed,true)));
}

function useRequest(read,invalidate) {
  const [busy,setBusy]=React.useState(""),[error,setError]=React.useState("");
  const live=React.useRef(false),locked=React.useRef(false);
  async function perform(step,args,verify,receive) {
    if (locked.current || !live.current) return;
    locked.current=true;setBusy(step);setError("");
    try {
      const reply=await read("workflow-recompute-revision-"+step,args);
      const value=await verify(reply);
      if (live.current) receive(value);
    } catch (err) {
      if (!live.current) return;
      if (step==="apply") invalidate();
      setError(err?.message || "修订未完成，请重新核对。");
    } finally {
      locked.current=false;
      if (live.current) setBusy("");
    }
  }
  React.useEffect(()=>{live.current=true;return ()=>{live.current=false;};},[]);
  return {busy,error,perform};
}

function useRevision({doc,read,saved}) {
  const [options,setOptions]=React.useState(null),[preview,show]=React.useState(null);
  const {kind,rev,versionId}=doc,base={kind,rev,versionId};
  const {busy,error,perform}=useRequest(read,()=>{show(null);setOptions(null);});
  function load() {
    perform("options",base,r=>verifyOptions(r.options,doc),setOptions);
  }
  React.useEffect(()=>{load();},[]);
  function compile(mode,indices) {
    if (mode==="correct" && !indices.length) return;
    const args={...base,mode,indices,snapshotSha256:options.snapshotSha256};
    perform("preview",args,r=>verifyPreview(r.preview,args,options),show);
  }
  function save() {
    const {view,choice}=preview;
    const args={...choice,reviewId:view.reviewId,pdfSha256:view.pdfSha256,claimsChecked:true};
    perform("apply",args,r=>verifySaved(r.saved,view),saved);
  }
  return {options,busy,error,preview,load,compile,save,cancel:()=>show(null)};
}

function Editor(props) {
  const {options,busy,error,preview,load,compile,save,cancel}=useRevision(props);
  const {kind,rev}=props.doc;
  return h("section",{"aria-label":"论文数值修订",className:"space-y-3 text-xs break-words"},
    h("div",{className:row},h("strong",{className:"text-sm"},(kind==="typ"?"Typst":"LaTeX")+" v"+rev+" · 数值修订"),
      button("返回科研成果",props.back,busy==="apply")),
    error && h("p",{role:"alert",className:"text-destructive"},error),
    busy && h("p",{role:"status"},labels[busy]),
    !options && !busy && error && button("重新核对来源",load,false),
    options && h("div",{hidden:!!preview},h(Selection,{options,busy:!!busy,preview:compile})),
    preview && h(Candidate,{view:preview.view,renderPage:props.renderPage,downloads:props.downloads,save,cancel,busy:!!busy}));
}

export function ResearchRevision(props) {
  return h(Editor,{...props,key:JSON.stringify(fields.map(k=>props.doc[k]))});
}
