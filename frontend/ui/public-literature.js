import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {ReviewEvidence} from "./sciauto-review-evidence.js";
import {ProjectReading} from "./sciauto-project-reading.js";
import {PaperShelf} from "./sciauto-paper-shelf.js";
import {Attachments} from "./sciauto-paper-attachments.js";
import {decodeBase64Bytes,downloadClick} from "./sciauto-downloads.js";
import * as pdf from "./pdf-D187QVMZ.js";
import {default as worker} from "./pdf.worker.min-B4zcPW5M.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const btn=(label,onClick,disabled)=>h(Button,{type:"button",size:"sm",variant:"outline",onClick,disabled},label);
const field=(label,value,set,multi=false)=>h("label",{className:"block my-1"},label,h(multi?"textarea":"input",
  {"aria-label":label,value,onChange:e=>set(e.target.value),className:"block w-full rounded border bg-background px-2 py-1"}));
const compact=s=>s.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu,"");

function uniqueOffset(page,text){
  for(let i=0;i+32<=text.length;i+=6){
    const probe=text.slice(i,i+32),pos=page.indexOf(probe);
    if(pos>=0&&pos===page.lastIndexOf(probe))return pos;
  }
  return -1;
}

function matchingItem(items,text){
  const runs=items.filter(i=>typeof i.str==="string");
  const lengths=runs.map(i=>compact(i.str).length);
  let offset=uniqueOffset(runs.map(i=>compact(i.str)).join(""),compact(text));
  if(offset<0)return null;
  for(let i=0;i<runs.length;i++){
    if(offset<lengths[i])return runs[i];
    offset-=lengths[i];
  }
  return null;
}

export async function pdfMark(source,passage){
  pdf.GlobalWorkerOptions.workerSrc=worker;
  const task=pdf.getDocument({data:decodeBase64Bytes(source),isEvalSupported:false});
  try{
    const document=await task.promise,page=await document.getPage(passage.page);
    const item=matchingItem((await page.getTextContent()).items,passage.text);
    if(!item)return null;
    const [,y]=page.getViewport({scale:1}).convertToViewportPoint(item.transform[4],item.transform[5]);
    return {page:passage.page,y,h:item.height,seq:Date.now()};
  }finally{await task.destroy();}
}

function StudyRow({work,choose,disabled}){
  const origins=work.origins.map(s=>s.source).join("、");
  return h("li",{className:"my-1"},btn(work.title,()=>choose(work),disabled),
    h("small",{className:"block"},[work.doi,origins,work.status,work.reason].filter(Boolean).join(" · ")));
}

function EvidenceTable({notes,open,busy}){
  if(!notes.length)return null;
  return h("table",{className:"w-full text-left", "aria-label":"论断证据表"},h("caption",null,"论断证据表"),
    h("tbody",null,notes.map(n=>h("tr",{key:n.id},h("td",{className:"border-b py-2"},
      h("strong",null,n.status),h("p",{className:"line-clamp-3"},n.claim),h("p",null,n.note),
      btn("打开引文 "+n.id.slice(0,8),()=>open(n.id),busy))))));
}

function sourceLabel(source){
  if(source.queued)return source.service+" · 尚未派发";
  if(source.pending)return source.service+" · 请求已派发，结果待查";
  if(source.deferred)return source.service+" · 已暂缓派发";
  const label=source.service+(source.status?" · HTTP "+source.status:"");
  if(source.error)return label+" · "+(source.error==="invalid-catalogue-response"?"返回的书目数据无效":source.error);
  if(source.status!==200)return label+" · 检索失败";
  return label+" · "+sourceCounts(source);
}

function sourceCounts(source){
  if(source.rawCount==null)return "返回数量未知";
  return ["已取回 "+source.rawCount+(source.reportedTotal==null?" 条，总数未知":" / "+source.reportedTotal+" 条"),
    source.missingDoi&&"缺少有效 DOI "+source.missingDoi+" 条",
    source.outOfScope&&"范围外 "+source.outOfScope+" 条"].filter(Boolean).join(" · ");
}

function SourceHistory({current,retry,busy}){
  return h("div",null,current.sources.map(s=>h("div",{key:s.service},
    h("small",null,sourceLabel(s)),s.queued&&btn("继续 "+s.service,()=>retry(s),busy),
    s.status===429&&h("span",null," · 可重试时间 "+s.retryAt+" "),
    s.retryable&&btn("重试 "+s.service,()=>retry(s),busy))),
    h("details",null,h("summary",null,"检索执行记录"),h("ol",{"aria-label":"检索执行记录"},
      current.attempts.map((s,i)=>h("li",{key:i},(s.date?s.date+" · ":"")+sourceLabel(s)+(s.retryAt?" · 等待至 "+s.retryAt:""))))));
}

export function Sources({current,choose,retry,busy}){
  if(!current)return null;
  return h("div",null,h("p",null,current.question),h("p",null,current.terms),
    h("p",null,"检索覆盖 · "+({complete:"已完成本次查询范围",partial:"部分覆盖",failed:"全部来源失败",unknown:"覆盖未知"}[current.coverage?.status] || "覆盖未知")),
    h(SourceHistory,{current,retry,busy}),
    btn("导出检索记录",event=>downloadClick(event,"search-"+current.id+".json",new Blob([JSON.stringify(current,null,2)],{type:"application/json"})),busy),
    h("ol",{"aria-label":"公开检索结果",className:"max-h-56 overflow-auto"},
      current.works.map(work=>h(StudyRow,{key:work.doi,work,choose,disabled:busy}))));
}

function PassageForm({data,select,busy}){
  if(!data)return null;
  return h("div",null,h("small",null,"OpenAlex DOI 核对 · HTTP "+data.recordStatus),
    h("ol",{"aria-label":"原文段落"},data.hits.map(p=>h("li",{key:p.anchor},btn(p.section+" · ¶"+p.number+
      (p.page?" · PDF 第 "+p.page+" 页":" · 页码待核"),()=>select(p),busy||!p.page),h("p",{className:"line-clamp-2"},p.text)))));
}

function SearchForm({search,busy}){
  const [question,setQuestion]=R.useState(""),[terms,setTerms]=R.useState(""),[scope,setScope]=R.useState("all");
  return h("form",{onSubmit:e=>{e.preventDefault();search(question,terms.trim()||question,scope);}},
    field("科研问题",question,setQuestion,true),field("检索词（可选）",terms,setTerms),
    h(StudioSelect,{"aria-label":"书目范围",value:scope,onChange:e=>setScope(e.target.value)},
      h("option",{value:"all"},"所有书目来源"),h("option",{value:"plos"},"PLOS 期刊")),
    h(Button,{size:"sm",type:"submit",disabled:busy||!question.trim()},"检索公开文献"));
}

function ReviewWork({work,run,api,current,reload,select,busy,show}){
  const [reason,setReason]=R.useState(""),[term,setTerm]=R.useState(""),[data,setData]=R.useState(null);
  const scope={key:current.id,doi:work.doi};
  async function openPdf(){
    const file=await api("paper-open",{key:"doi:"+work.doi});
    show({pdf:file.pdf,edition:{key:file.id,sha:file.sha},label:work.title+" · "+work.doi+" · "+file.pages+" 页"});
  }
  async function screen(include){
    try{const result=await (include && work.edition ? api("public-refresh",{...scope,reason}) : api("public-screen",{...scope,include,reason}));setData(null);
      if(result.paperKey)await openPdf();
    }finally{await reload(current.id);}
  }

  return h("section",{"aria-label":"文献筛选",className:"my-2 border-t"},h("strong",null,work.title),
    field("筛选理由",reason,setReason),btn(work.edition ? "重新核取原文版本" : "纳入并保存开放全文",()=>run(()=>screen(true)),busy||!reason.trim()),
    btn("排除这篇文献",()=>run(()=>screen(false)),busy||!reason.trim()),
    work.status==="纳入"&&(work.edition?h("div",null,field("段落检索词",term,setTerm),
      btn("定位原文段落",()=>run(async()=>setData(await api("public-passages",{...scope,query:term}))),busy||!term.trim()),
      h(PassageForm,{data,select,busy})):btn("打开已保存的出版 PDF",()=>run(openPdf),busy)),
    h(Attachments,{key:scope.key+work.doi,api,scope,show,run,busy}));
}

function Annotate({p,save,busy}){
  const [claim,setClaim]=R.useState(p.text),[note,setNote]=R.useState("");
  return h("section",{"aria-label":"生成段落引用"},h("p",null,p.section+" · ¶"+p.number),
    h(StudioSelect,{"aria-label":"选择原文引句",defaultValue:"",onChange:e=>setClaim(e.target.value?p.statements[Number(e.target.value)-1]:p.text)},
      h("option",{value:""},"引用完整段落"),p.statements.map((s,i)=>h("option",{key:i,value:i+1},"原句 "+(i+1)+" · "+s.slice(0,60)))),
    field("待核论断",claim,setClaim,true),field("阅读批注",note,setNote,true),
    h("small",null,"原段或其中的完整原句可生成直接引文。改写的论断保留待核。"),
    btn("生成并保存引用",()=>save(claim,note),busy||!claim.trim()));
}

function CitationText({value}){
  if(!value)return null;
  const p=value.passage;
  return h("article",{"aria-label":"已定位的出版原文","data-anchor":p.anchor,"data-xml":value.xmlSha,
    "data-pdf":value.pdfSha,"data-page":p.page,"data-paragraph":p.number,"data-pdf-y":value.mark?.y},
    h("p",null,value.reference),h("mark",{"data-publisher-text":true},p.text),
    h("p",null,value.note),h("small",null,value.mark?"已定位出版 PDF 文字行":"已定位出版社 XML 原段"));
}

function useLiterature(api,show){
  const [loaded,setLoaded]=R.useState({current:null,searches:[],notes:[]}),[doi,setDoi]=R.useState(""),[p,select]=R.useState(null),[opened,display]=R.useState(null);
  const [loadError,setLoadError]=R.useState("");
  async function reload(key){const next=await api("public-results",{key});setLoaded(next);}
  async function switchCase(key){setDoi("");select(null);display(null);await reload(key);}
  R.useEffect(()=>{let active=true;api("public-results",{key:null}).then(v=>{if(active)setLoaded(v);}).catch(e=>{if(active)setLoadError(e.message);});return ()=>{active=false;};},[]);
  async function search(question,terms,scope){const found=await api("public-search",{question,terms,scope,intent:crypto.randomUUID()});await switchCase(found.id);}
  async function retry(source){
    const key=loaded.current.id;await api("public-retry",{key,service:source.service,attempt:source.attempt});await reload(key);
  }
  async function open(identity){
    display(null);show({});
    const v=await api("public-reopen",{identity}),mark=await pdfMark(v.pdf,v.passage);
    if(mark)show({pdf:v.pdf,edition:{key:"local:"+v.pdfSha,sha:v.pdfSha},label:v.passage.doi+" · PDF 第 "+v.passage.page+" 页",mark});
    display({...v,mark});
  }
  async function save(claim,note){
    const r=await api("public-cite",{key:loaded.current.id,doi:p.doi,n:p.number,token:p.anchor,claim,note});
    await reload(loaded.current.id);await open(r.id);
  }
  const current=loaded.current,work=current?.works.find(w=>w.doi===doi);
  return {current,work,p,opened,loadError,retry,reload,select,switchCase,search,open,save,
    choose:w=>{setDoi(w.doi);select(null);},searches:loaded.searches,notes:loaded.notes};
}

function History({model,run}){
  if(model.searches.length<2)return null;
  return h(StudioSelect,{"aria-label":"检索历史",value:model.current.id,onChange:e=>run(()=>model.switchCase(e.target.value))},
    model.searches.map(row=>h("option",{value:row.id,key:row.id},row.question)));
}

function Selection({model,api,run,locked,show}){
  const {current,work,p,reload,select}=model;
  return h(R.Fragment,null,work&&h(ReviewWork,{key:work.doi,work,run,api,current,reload,select,busy:locked,show}),
    p&&h(Annotate,{key:p.anchor,p,save:(...args)=>run(()=>model.save(...args)),busy:locked}));
}

export function PublicLiterature({api,show,run,busy,writable}){
  const model=useLiterature(api,show),locked=busy||!writable;
  return h("details",{className:"border-b pb-2"},h("summary",{className:"cursor-pointer font-medium"},"公开文献与论断"),
    model.loadError&&h("p",{role:"alert"},model.loadError),
    h(ReviewEvidence,{api,run,show,busy,writable}),
    h(ProjectReading,{api,run,show,busy,locate:pdfMark,CitationText}),
    h(PaperShelf,{api,run,show,busy,writable,revision:model.current}),
    h(SearchForm,{busy:locked,search:(...args)=>run(()=>model.search(...args))}),
    h(History,{model,run}),h(Sources,{current:model.current,choose:model.choose,retry:s=>run(()=>model.retry(s)),busy:locked}),
    h(Selection,{model,api,run,locked,show}),h(EvidenceTable,{notes:model.notes,open:id=>run(()=>model.open(id)),busy}),
    h(CitationText,{value:model.opened}));
}
