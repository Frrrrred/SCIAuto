// Primary Workspace 3: Literature Verification, Pre-Submission Release Gate & Figure Archive.
import { DownloadPanel, downloadArtifact } from "../components/project-downloads.js";
import { n as react, ErrorBoundary } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { AcademicClosuresCard, statisticsDetails, statisticsStatus } from "./sciauto-context-rail-ext.js";
import {
  BookSvg,
  CitationSealSvg,
  SearchLensSvg,
  TargetSvg,
  CodeSvg,
  ChartSvg,
  EditPenSvg,
  DownloadSvg,
  SaveSvg,
  GlobeSvg,
  SendPromptSvg,
  CloseXSvg,
} from "./sciauto-icons.js";
import { WorkspaceHeader, AccessibleTabs } from "../components/tabs.js";
import { DonutScoreRing } from "../components/visual-graphics.js";
import { ProjectPathPickerField } from "../components/member-picker-field.js";
import {
  StructuredStudyDesignForm,
  LiteratureShelfAndReadingPanel,
  BibtexAndDraftCompilerPanel,
  FigureArchiveGallery,
} from "../workspaces/manuscript-suite.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

function downloadReceipt(record, filename, downloads) {
  const blob=new Blob([JSON.stringify(record,null,2)],{type:"application/json"});
  return downloadArtifact(downloads,filename,blob);
}

export function exportSearchReceipt(record,downloads) {
  return downloadReceipt(record, "search-" + (record.coverage?.searchId || "unknown") + ".json",downloads);
}

function completeText(value) {
  return typeof value==="string"&&value.trim().length>0;
}

function checkedSearch(result, query) {
  const coverage=result?.coverage;
  if (!completeText(result?.id) || coverage?.searchId!==result.id ||
      ![result.terms,result.question].every(completeText)) throw Error("检索记录不完整，请重新检索");
  if (!Array.isArray(result.works) || result.works.some(w=>!completeText(w?.doi)||!completeText(w.title)))
    throw Error("候选论文无效");
  if (query && (result.question!==query || result.terms!==query)) throw Error("检索条件与回执不符");
  return result;
}

function searchCoverage({coverage,works,sources}) {
  const attempts=Array.isArray(coverage.attempts)?coverage.attempts:sources;
  return h("div",{className:"flex flex-wrap items-center gap-1.5 text-[11px]"},
    [coverage.status&&"覆盖状态："+coverage.status,"候选文献："+works.length+" 篇",
      ...(Array.isArray(attempts)?attempts:[]).filter(a=>a?.source&&a.state).map(a=>a.source+": "+a.state)].filter(Boolean).map((text,key)=>
      h("span",{key,className:"sciauto-chip font-mono"},text)));
}

function checkedHits(result,work) {
  if (!Array.isArray(result?.hits) || !Number.isSafeInteger(result.total) || result.total<result.hits.length)
    throw Error("原文检索结果不完整");
  for (const p of result.hits) {
    if (p?.doi!==work.doi || p.edition!==work.edition || ![p.anchor,p.section,p.text].every(completeText) ||
        !Number.isSafeInteger(p.number) || p.number<1) throw Error("段落与当前文献版本不符，请重新定位");
  }
  return result;
}

function checkedNote(note,key,p,reason) {
  const fields=["doi","edition","anchor","number","page","section","text"];
  if (!completeText(note?.id) || note.query!==key || note.status!=="原文支持" || note.claim!==p.text.trim() ||
      note.note!==reason || fields.some(field=>note.passage?.[field]!==p[field]))
    throw Error("来源待复核，请重新定位段落");
  return note.id;
}

function passageField(label,value,change,disabled,placeholder) {
  return h("label",{className:"sciauto-field"},h("span",null,label),
    h("input",{value,disabled,placeholder,"aria-label":label,onChange:e=>change(e.target.value),className:"w-full text-xs"}));
}

function PassageMatches({results,action,cite,writable}) {
  if (!results) return null;
  return h("div",{className:"space-y-2"},
    h("p",{role:"status"},"匹配 "+results.total+" 段，显示 "+results.hits.length+" 段"),
    results.hits.map(p=>{
      const located=Number.isSafeInteger(p.page)&&p.page>0;
      return h("article",{key:p.anchor,className:"space-y-1.5 rounded-lg border bg-card p-2"},
        h("p",{className:"text-xs leading-relaxed text-foreground"},
          p.section+" · "+(located?"第 "+p.page+" 页":"页码待定位")+" · "+p.text),
        h("div",{className:"flex justify-end"},action("加入设计卡",signal=>cite(signal,p),!located||!writable)));
    }));
}

function PassageSelection({record,setRecord,api,action,writable,useSource,pending,reset}) {
  const [doi,select]=React.useState("");
  const work=record.works.find(w=>w.doi===doi);
  const [term,setTerm]=React.useState(""), [reason,setReason]=React.useState("");
  const [results,show]=React.useState(null);
  const key=record.id, note=reason.trim();
  const included=work?.status==="纳入";
  function changeWork(value) {
    reset(); show(null); setReason(""); setTerm("");
    select(value);
  }
  async function screen(signal) {
    show(null);
    const r=await api("public-screen",{key,doi,include:true,reason:note},signal);
    if (r?.query!==key || r.doi!==doi || r.reason!==note || r.status!=="纳入" ||
        (!r.edition && r.paperKey!=="doi:"+doi)) throw Error("文献纳入回执不符，请重新核对");
    const updated={...work,status:r.status,edition:r.edition};
    setRecord({...record,works:record.works.map(w=>w===work?updated:w)});
  }
  async function lookup(signal) {
    show(null);
    const result=await api("public-passages",{key,doi,query:term.trim()},signal);
    show(checkedHits(result,work));
  }
  async function cite(signal,p) {
    const saved=await api("public-cite",{key,doi,n:p.number,token:p.anchor,claim:p.text,note},signal);
    const identity=checkedNote(saved,key,p,note);
    const original=await api("public-reopen",{identity},signal);
    if (checkedNote(original,key,p,note)!==identity) throw Error("引用标识已变化，请重新定位");
    useSource({title:work.title,doi,source:{noteId:identity,paperId:doi,edition:p.edition,anchor:p.anchor,quote:p.text}});
  }
  return h("div",{className:"space-y-2 rounded-xl border bg-background/80 p-2.5"},
    h("p",{className:"font-medium text-foreground"},record.question),
    searchCoverage(record),
    h("label",{className:"sciauto-field"},h("span",null,"候选论文"),
      h(StudioSelect,{value:doi,disabled:pending,"aria-label":"选择近邻",onChange:e=>changeWork(e.target.value),className:"w-full text-xs"},
        h("option",{value:""},"选择论文"),
        record.works.map(w=>h("option",{key:w.doi,value:w.doi},w.title+" · "+w.doi)))),
    h("div",{className:"sciauto-form-grid"},
      passageField("引用说明",reason,setReason,pending,"引用目的…"),
      passageField("段落关键词",term,v=>{reset();show(null);setTerm(v);},pending,"样本量、指标或设置…")),
    h("div",{className:"flex flex-wrap items-center gap-1.5"},
      action("纳入文献",screen,!work||!note||!writable),
      action("定位段落",lookup,!included||!work.edition||!term.trim(),"outline")),
    included&&h("p",{role:"status"},work.edition?"已纳入，可定位原文段落":"已纳入 PDF，请在书架核对全文。此版本没有可定位的 XML 段落。"),
    h(PassageMatches,{results,action,cite,writable}));
}

function PassageEvidence({request,project,chat,writable,useSource}) {
  const [record,setRecord]=React.useState(null), [query,setQuery]=React.useState("");
  const {busy:pending,error,run,reset}=useOperation();
  const retry=React.useRef(null);
  async function api(name,data,signal) {
    signal.throwIfAborted();
    const result=await request(name,{project,chat,...data},signal);
    signal.throwIfAborted();
    return result;
  }
  const action=(label,task,disabled=false,variant="secondary")=>h(Button,{
    size:"sm",variant,disabled:pending||disabled,onClick:()=>{if(!disabled)run(task);}
  },label);
  async function search(signal) {
    setRecord(null);
    const terms=query.trim();
    retry.current??=crypto.randomUUID();
    const result=await api("public-search",{question:terms,terms,scope:"all",intent:retry.current},signal);
    setRecord(checkedSearch(result,terms));
    retry.current=null;
  }
  async function restore(signal) {
    setRecord(null);
    const data=await api("public-results",{key:null},signal);
    if (data?.current===null) throw Error("当前会话暂无已保存检索");
    const saved=checkedSearch(data?.current);
    setQuery(saved.terms); setRecord(saved); retry.current=null;
  }
  return h("details",{className:"sciauto-disclosure space-y-2.5 text-xs"},
    h("summary",null,"原文检索"),
    h("div",{className:"mt-2 space-y-2.5"},
      passageField("检索词",query,v=>{reset();retry.current=null;setQuery(v);setRecord(null);},pending,"输入研究问题或方法…"),
      h("div",{className:"flex flex-wrap items-center gap-1.5"},
        action("检索",search,!query.trim()||!writable,"default"),action("已保存检索",restore,false,"outline")),
      record&&h(PassageSelection,{key:record.id,record,setRecord,api,action,writable,useSource,pending,reset}),
      notice(error)));
}

function reviewFingerprint(gate) {
  return JSON.stringify([gate.passed, gate.prose, gate.integrity, gate.coverage, gate.violations, gate.bodyReview]);
}

// Percentages describe reported coverage only. A failed check can have full coverage.
export function releaseMetrics(report) {
  const {prose, integ, gate} = report || {};
  const statistics = statisticsStatus(integ);
  const inputs = Object.values(integ?.inputCoverage || {});
  const cov = gate?.coverage;
  const traced = ["Claims","Figures"].map(key => [cov?.["checked"+key], cov?.["required"+key]]);
  const valid = traced.every(([n,total]) => Number.isSafeInteger(n) && Number.isSafeInteger(total) &&
    n >= 0 && n <= total);
  const status = (check, count, unit) => !check ? "未核查" :
    check.passed === true ? "通过" : check.assessment === "unchecked" ? "待补输入" :
    Number.isSafeInteger(count) && count > 0 ? `${count} ${unit}` : "待核对";
  function metric(label, check, detail, n = 0, total = 0) {
    return {
      label,
      score: total ? Math.round(n / total * 100) : null,
      meta: total ? `${detail} · 覆盖 ${n}/${total}` : detail,
      tone: !check ? "sky" : check.passed ? "emerald" : "amber",
    };
  }
  return [
    metric("学术表达", prose, status(prose, prose?.totalViolations, "处")),
    metric("统计规范", integ && statistics, statistics.label,
      inputs.filter(v => v === true).length, inputs.every(v => typeof v === "boolean") ? inputs.length : 0),
    metric("引用核对", gate, status(gate, gate?.violations?.length, "项"),
      valid ? traced[0][0]+traced[1][0] : 0, valid ? traced[0][1]+traced[1][1] : 0),
  ];
}

export function ManuscriptAndLiteratureWorkspace({active=true,...props}) {
  const key = JSON.stringify([props.project?.id, props.session?.id]);
  return h(KeepVisited, {...props,key,active,panel:ManuscriptScope});
}

function useFigureListing(project, request) {
  const [figures, setFigures] = React.useState([]);
  const [vectorCount, setVectorCount] = React.useState(0);
  const pending = React.useRef(null);
  const refreshFigures = React.useCallback(() => {
    pending.current?.abort();
    if (!project || !request) return;
    const controller = new AbortController();
    pending.current = controller;
    const {signal} = controller;
    function load(action, publish) {
      request(action, {project}, signal).catch(() => null).then(res => {
        if (signal.aborted) return;
        const rows = res?.items ?? res;
        publish(Array.isArray(rows) ? rows : []);
      });
    }
    load("image-gallery", setFigures);
    load("vectors", rows => setVectorCount(rows.length));
  }, [project, request]);
  React.useEffect(() => {
    refreshFigures();
    return () => pending.current?.abort();
  }, [refreshFigures]);
  return {figures, vectorCount, refreshFigures};
}

// Each panel owns its in-flight operation. Invalidating it also retires queued callbacks.
function useOperation() {
  const pending = React.useRef(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  React.useLayoutEffect(() => () => pending.current?.abort(), []);
  function reset() {
    pending.current?.abort();
    pending.current = null;
    setBusy(false);
    setError("");
  }
  async function run(task) {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    const {signal} = controller;
    setBusy(true);
    setError("");
    try { await task(signal); }
    catch (e) { if (!signal.aborted) setError(e?.message || "请求未完成"); }
    finally {
      if (!signal.aborted) {
        pending.current = null;
        setBusy(false);
      }
    }
  }
  return {run, reset, busy, error, setError};
}

function notice(error) {
  return error && h("p", {role:"alert", className:"rounded-lg px-3 py-1.5 sciauto-banner-error"}, error);
}

function doiKey(value) {
  return String(value || "").trim().replace(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)/i, "").toLowerCase();
}

function doiResult(result, term) {
  if (result?.ok === false || typeof result?.verified !== "boolean")
    throw Error(result?.error || "DOI 核验回执不完整");
  if (result.verified && doiKey(result.doi) !== doiKey(term))
    throw Error("核验结果与输入的 DOI 不符");
  return result;
}

function validAttempt(attempt) {
  return completeText(attempt?.source || attempt?.id) && completeText(attempt.state);
}

function failedSearchRecord(coverage,items,attempts) {
  return attempts.length>0 && !items.length && ["failed","unknown"].includes(coverage.status);
}

function searchResult(result) {
  const items = result?.items ?? result?.results;
  if (!Array.isArray(items) || items.some(row => !row || typeof row !== "object"))
    throw Error(result?.error || "检索未返回有效的文献清单");
  const coverage = result.coverage || {status:"unknown"};
  const attempts = coverage.attempts ?? [];
  if (!Array.isArray(attempts) || !attempts.every(validAttempt)) throw Error("检索来源回执不完整");
  // A failed multi-source search can still return an exportable source-by-source record.
  if (result.ok===false && !failedSearchRecord(coverage,items,attempts))
    throw Error(result.error || "检索失败，未收到有效的来源记录");
  return {...result, items, coverage};
}

function useResearch(send) {
  const {run,reset,busy,error} = useOperation();
  const [searchQuery, setSearchQuery] = React.useState("");
  const [doiInput, setDoiInput] = React.useState("");
  const [titleInput, setTitleInput] = React.useState("");
  const [searchReceipt, setSearchReceipt] = React.useState(null);
  const [doiReport, setDoiReport] = React.useState(null);
  const [omniMode, setMode] = React.useState("search");
  const primary = React.useRef(null);
  const [focusRequest,focus] = React.useReducer(n=>n+1,0);
  React.useLayoutEffect(()=>{
    if (focusRequest) primary.current?.focus?.();
  },[focusRequest]);
  function editResearch(set, clear, value) {
    reset();
    set(value);
    clear(null);
  }
  function setOmniMode(mode) {
    if (mode !== omniMode) { reset(); setMode(mode); }
  }
  function followUp(query) {
    setMode("search");
    editResearch(setSearchQuery, setSearchReceipt, query);
    focus();
  }
  function prepareDoi(paper) {
    setOmniMode("doi");
    setDoiReport(null);
    setDoiInput(paper.doi);
    setTitleInput(paper.title || "");
    focus();
  }
  function runResearch(e) {
    e.preventDefault?.();
    const doi = omniMode === "doi";
    const term = (doi ? doiInput : searchQuery).trim();
    if (!term) return;
    run(async signal => {
      const args = doi
        ? {tool:"verify_doi_bibtex", toolArgs:{doi:term, expected_title:titleInput.trim()}}
        : {tool:"paper_search", toolArgs:{query:term, max_results:8}};
      (doi ? setDoiReport : setSearchReceipt)(null);
      const res = await send({action:"mcp-research", ...args}, signal);
      if (signal.aborted) return;
      if (doi) setDoiReport(doiResult(res,term));
      else setSearchReceipt(searchResult(res));
    });
  }
  return {omniMode,setOmniMode,searchQuery,setSearchQuery,doiInput,setDoiInput,titleInput,setTitleInput,
    searchReceipt,setSearchReceipt,doiReport,setDoiReport,runResearch,editResearch,followUp,prepareDoi,focus,primary,busy,error};
}

function ResearchPanel({research,onInsertPrompt,downloads}) {
  const {omniMode,setOmniMode,searchQuery,setSearchQuery,doiInput,setDoiInput,titleInput,setTitleInput,
    setSearchReceipt,setDoiReport,runResearch,editResearch,busy,error}=research;
  const search=omniMode==="search";
  const receipt=search ? research.searchReceipt : null;
  const attempts=receipt?.coverage.attempts || [];
  const names=[...new Set(attempts.map(a=>a.source || a.id).filter(Boolean))];
  const input=(label,value,set,placeholder,mono=false)=>h("input",{
    ref:set===setTitleInput ? null : research.primary,
    "aria-label":label,value,placeholder,className:"sciauto-omni-input"+(mono?" font-mono":""),
    onChange:e=>editResearch(set,search?setSearchReceipt:setDoiReport,e.target.value),
  });
  return h(React.Fragment,null,
    h("form",{onSubmit:runResearch,"data-academic-omnibar":"true",className:"sciauto-omni-bar"},
      h("div",{className:"sciauto-segmented shrink-0"},
        [["search","文献检索",SearchLensSvg],["doi","DOI 核验",CitationSealSvg]].map(([id,label,Icon])=>
          h("button",{key:id,type:"button","data-active":String(omniMode===id),"aria-pressed":omniMode===id,
            onClick:()=>setOmniMode(id),className:"sciauto-segmented-btn inline-flex items-center gap-1"},
            h(Icon,{className:"size-3"}),label))),
      search?input("学术文献检索词",searchQuery,setSearchQuery,"输入关键词、标题或作者…"):
        h(React.Fragment,null,
          input("待核验 DOI",doiInput,setDoiInput,"DOI (10.1038/s41586-021-03819-2)…",true),
          input("预期论文标题核对",titleInput,setTitleInput,"预期标题（选填）…")),
      h("div",{className:"flex items-center gap-1.5 shrink-0"},
        names.length>0&&h("span",{className:"sciauto-chip font-mono",title:names.join(" · ")},
          h(GlobeSvg,{className:"size-3"}),"已查询 "+names.length+" 源"),
        h(Button,{type:"submit",size:"sm",variant:"default",disabled:busy||!(search?searchQuery:doiInput).trim(),
          className:"rounded-full"},busy?"…":search?"检索":"核验"),
        receipt&&h("button",{type:"button","aria-label":"导出检索记录",title:"导出检索 JSON 回执",
          onClick:()=>exportSearchReceipt(receipt,downloads),className:"sciauto-icon-action"},h(DownloadSvg,{className:"size-3.5"})))),
    error&&h("div",{role:"alert",className:"sciauto-banner-error flex flex-wrap items-center justify-between gap-2 px-3 py-1.5"},
      error,h(Button,{type:"button",variant:"ghost",size:"sm",onClick:runResearch},search?"重新检索":"重新核验")),
    receipt&&h(SearchResults,{receipt,onInsertPrompt,research}),
    !search&&research.doiReport&&h(DoiReport,{doiReport:research.doiReport,setDoiReport}));
}

function searchCoverageChips(coverage) {
  return h(
        "div",
        { role: "status", className: "flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground" },
        h("span", { className: "sciauto-chip font-mono" }, `覆盖 · ${{ complete: "完成", partial: "部分", failed: "失败", unknown: "未知" }[coverage.status] || "未知"}`),
        (Array.isArray(coverage.attempts) ? coverage.attempts : []).map((a) =>
          h("span", { key: a.id || a.source, className: "sciauto-chip font-mono" }, [a.source, a.state].filter(Boolean).join(":")),
        ),
      );
}

function coverageText(failed,retry,empty) {
  if (failed) return "检索失败，无法确认匹配文献。";
  if (retry) return "部分来源未能完成检索，结果可能不完整。";
  return empty ? "未找到匹配文献，请尝试更短的检索词。" : "";
}

function searchNotice(receipt) {
  const {coverage,items} = receipt;
  const failed=receipt.ok===false || coverage.status==="failed";
  const truncated=coverage.truncated===true;
  const attempts=coverage.attempts || [];
  const problems=attempts.filter(a=>["failed","unsupported","unknown"].includes(a.state));
  const partial=coverage.status==="partial" && !truncated;
  const retry=failed || partial || problems.length>0;
  const text=coverageText(failed,retry,!items.length && !truncated);
  return {failed,truncated,problems,retry,text};
}

function SearchNotice({receipt,research}) {
  const {failed,truncated,problems,retry,text}=searchNotice(receipt);
  const count=receipt.items.length;
  if (!text && !truncated) return null;
  return h("div",{className:"space-y-1.5 text-muted-foreground"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      text && h("span",{role:failed?"alert":"status"},text),
      truncated && h("span",{role:"status"},count ? "仅显示 "+count+" 篇，建议缩小检索范围。" : "返回的记录不完整，请调整检索词。"),
      truncated && h(Button,{size:"sm",variant:"secondary",onClick:research.focus},"调整检索词"),
      retry && h(Button,{size:"sm",variant:"secondary",onClick:research.runResearch},"重新检索"),
      !count && h(Button,{size:"sm",variant:"ghost",onClick:()=>research.followUp("")},"清空检索词")),
    problems.map(a=>{
      const message=a.error || receipt.sourceErrors?.[a.source];
      return completeText(message) && h("p",{key:a.id || a.source,style:{overflowWrap:"anywhere"}},a.source || a.id," · ",message);
    }));
}

function SearchResults({receipt,onInsertPrompt,research}) {
  const papers=receipt.items;
  return h(React.Fragment,null,
    searchCoverageChips(receipt.coverage),
    h(SearchNotice,{receipt,research}),
    papers.length > 0 &&
      h(
        "section",
        { className: "sciauto-rail-card space-y-2" },
        h("strong", { className: "block text-foreground" }, `已返回 ${papers.length} 篇去重文献`),
        h(
          "div",
          { className: "sciauto-bento-2" },
        papers.map((p,idx)=>h(PaperResult,{key:p.doi||p.title||idx,p,onInsertPrompt,prepareDoi:research.prepareDoi})))));
}

function PaperResult({p,onInsertPrompt,prepareDoi}) {
  return h(
    "article",
    { className: "sciauto-topo-tile items-start" },
    h(
      "div",
      { className: "min-w-0 flex-1 space-y-1" },
      h("strong", { className: "block truncate text-foreground" }, p.title || "未命名文献"),
      Array.isArray(p.authors) &&
        p.authors.length > 0 &&
        h("p", { className: "truncate text-[11px] text-muted-foreground" }, p.authors.slice(0, 4).join(", ")),
      h(
        "div",
        { className: "flex flex-wrap items-center gap-1.5" },
        h("span", { className: "sciauto-chip font-mono text-teal-500" }, `${p.source || "文献"}${p.year ? " · " + p.year : ""}`),
        p.doi
          ? h("button",{type:"button","aria-label":"核验 DOI "+p.doi,title:"带入 DOI 和标题，确认后核验",
              className:"sciauto-chip font-mono max-w-full",onClick:()=>prepareDoi(p)},
              h("span",{className:"truncate"},p.doi),"核验")
          : p.arxivId && h("code", { className: "font-mono text-[10px] text-muted-foreground" }, `arXiv: ${p.arxivId}`),
      ),
    ),
    onInsertPrompt &&
      h(
        "button",
        {
          type: "button",
          "aria-label": `引用文献 ${p.title || ""}`,
          title: "引用至对话",
          onClick: () => onInsertPrompt(`请参考并核实文献《${p.title}》(${p.doi || p.arxivId || p.year || ""}) 的方法与结论：`),
          className: "sciauto-icon-action shrink-0",
        },
        h(SendPromptSvg, { className: "size-3.5" }),
      ),
  );
}

function DoiReport({doiReport,setDoiReport}) {
  return h(
    "section",
    { className: "sciauto-rail-card space-y-1.5" },
    h(
      "div",
      { className: "flex items-center justify-between" },
      h(
        "strong",
        { className: doiReport.verified ? "text-emerald-600" : "text-destructive" },
        doiReport.verified ? `✓ DOI 核验通过 · ${doiReport.metadata?.title || doiReport.doi}` : `⚠ DOI 未通过 · ${doiReport.error || doiReport.doi}`,
      ),
      h("button", { type: "button", "aria-label": "关闭 DOI 报告", onClick: () => setDoiReport(null), className: "sciauto-icon-action" }, h(CloseXSvg, { className: "size-3.5" })),
    ),
    doiReport.bibtex && h("pre", { className: "sciauto-code-block whitespace-pre-wrap" }, doiReport.bibtex),
  );
}

function useReleaseWatch(report, read, revoke) {
  React.useEffect(() => {
    if (!report?.gate.bodyReview?.version) return;
    const previous = reviewFingerprint(report.gate);
    const controller = new AbortController();
    const {signal} = controller;
    let checking = false;
    async function refresh() {
      if (checking) return;
      checking = true;
      try {
        const current = await read("release-gate", {}, signal);
        if (!signal.aborted && reviewFingerprint(current) !== previous)
          revoke("稿件、证据或审阅已更新，请重新核验");
      } catch (e) {
        if (!signal.aborted) revoke(e.message);
      } finally { checking = false; }
    }
    const timer = setInterval(refresh,5000);
    globalThis.window?.addEventListener("focus", refresh);
    return () => {
      controller.abort();
      clearInterval(timer);
      globalThis.window?.removeEventListener("focus", refresh);
    };
  }, [report]);
}

function useReleaseGate({project,session,writable,onManuscriptGatePass,active}, send) {
  const {run,reset,busy,error,setError} = useOperation();
  const [releasePath, setReleasePath] = React.useState("draft.md");
  const [manifestPath, setManifestPath] = React.useState("");
  const [savedReport, setReleaseReport] = React.useState(null);
  const [reason,setReason] = React.useState("");
  const [verdict,setVerdict] = React.useState("uncertain");
  const selection = JSON.stringify([project?.id, session?.id, releasePath.trim(), manifestPath.trim()]);
  const [showGatePaths, setShowGatePaths] = React.useState(false);
  const releaseReport = savedReport?.selection === selection ? savedReport : null;
  function revoke(detail="") {
    setReleaseReport(null);
    setError(detail);
    onManuscriptGatePass?.(false);
  }
  React.useLayoutEffect(() => {
    reset();
    revoke();
    setReason("");
    setVerdict("uncertain");
  }, [selection,active]);
  function gateRequest(action, extra, signal) {
    return send({action,path:releasePath.trim(),manifestPath:manifestPath.trim(),chat:session?.id,...extra},signal);
  }
  useReleaseWatch(releaseReport,gateRequest,revoke);
  async function check(signal) {
    const gate = await gateRequest("release-gate",{},signal);
    if (signal.aborted) return;
    setReleaseReport({prose:gate.prose, integ:gate.integrity, gate, selection});
    onManuscriptGatePass?.(gate.passed === true && gate.prose?.passed === true && statisticsStatus(gate.integrity).passed);
  }
  function runReleaseGate() {
    if (project?.id) run(signal=>{revoke();return check(signal);});
  }
  function review(subject,decision) {
    if (!writable || !reason.trim() || !releaseReport) return;
    const scope=releaseReport.gate.bodyReview;
    run(async signal=>{
      revoke();
      await gateRequest("review-release-source",{subject,decision,reason,version:scope.version,
        base:scope.decisions[subject]?.revision || 0},signal);
      if (signal.aborted) return;
      setReason("");
      await check(signal);
    });
  }
  return {releasePath,setReleasePath,manifestPath,setManifestPath,showGatePaths,setShowGatePaths,
    releaseReport,reason,setReason,verdict,setVerdict,review,runReleaseGate,busy,error};
}

function GatePanel({project,request,tourSpotlight,writable,gate}) {
  const {releasePath,setReleasePath,manifestPath,setManifestPath,showGatePaths,setShowGatePaths,
    releaseReport,runReleaseGate,busy,error}=gate;
  return h(
    "section",
    {
      "data-manuscript-release-gate": "true",
      "data-tour-anchor": "manuscript",
      "data-tour-spotlight": tourSpotlight === "manuscript" ? "true" : undefined,
      className: "sciauto-rail-card space-y-2.5",
    },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex items-center gap-2" },
        h("span", { className: "sciauto-icon-badge" }, h(CitationSealSvg, { className: "size-3.5" })),
        h("strong", { className: "font-semibold text-foreground" }, "稿件核查"),
        h(
          "button",
          {
            type: "button",
            "aria-label": "切换定稿核验路径配置",
            title: "修改文稿路径",
            onClick: () => setShowGatePaths((v) => !v),
            className: "sciauto-micro-chip inline-flex items-center gap-1 font-mono",
          },
          releasePath || "draft.md",
          h(EditPenSvg, { className: "size-2.5" }),
        ),
      ),
      h(Button, { size: "sm", variant: "default", disabled: busy || !project?.id, onClick: runReleaseGate, className: "rounded-full" }, busy ? "检查中…" : "开始检查"),
    ),
    showGatePaths &&
      h(
        "div",
        { className: "sciauto-drawer-card sciauto-form-grid" },
        h(
          "div",
          { className: "sciauto-field" },
          h("span", null, "文稿路径"),
          h(ProjectPathPickerField, {
            project,
            request,
            mode: "academic",
            ariaLabel: "定稿核验文件路径",
            value: releasePath,
            onChange: setReleasePath,
            placeholder: "draft.md 或 main.tex",
          }),
        ),
        h(
          "div",
          { className: "sciauto-field" },
          h("span", null, "审查清单（选填）"),
          h(ProjectPathPickerField, {
            project,
            request,
            mode: "file",
            ariaLabel: "投稿审查清单路径",
            value: manifestPath,
            onChange: setManifestPath,
            placeholder: "release-manifest.json",
          }),
        ),
      ),
    h(
      "div",
      { className: "sciauto-donut-grid" },
      releaseMetrics(releaseReport).map(metric => h(DonutScoreRing, {...metric, key:metric.label})),
    ),
    notice(error),
    releaseReport && h(GateDetails,{gate,writable,releaseReport}));
}

function IntegrityDetails({report}) {
  if (!report) return null;
  const {inputs,rules} = statisticsDetails(report);
  return h("section",{className:"mt-2 space-y-1 text-xs", "aria-label":"统计核验明细"},
    h("p",{className:"font-medium"}, "统计规范 · ", statisticsStatus(report).label),
    h("p",{className:"text-muted-foreground"},"覆盖率仅表示可用输入占比。静态规则不验证实际运行结果。"),
    inputs.map(row=>h("p",{key:row},row)),
    rules.map(row=>h("p",{key:row,className:"text-muted-foreground"},row)),
    Array.isArray(report.findings) && report.findings.map((item,index)=>
      h("p",{key:index,className:"break-words"}, [item?.detail,item?.remediation].filter(Boolean).join(" "))));
}

function GateDetails({gate,writable,releaseReport}) {
  const {reason,setReason,verdict,setVerdict,review,busy}=gate;
  const scope=releaseReport.gate.bodyReview;
  return h(
    "details",
    { className: "sciauto-disclosure space-y-2" },
    h(
      "summary",
      null,
      `核验明细${releaseReport.gate?.coverage ? ` · 清单 ${releaseReport.gate.coverage.checkedClaims}/${releaseReport.gate.coverage.requiredClaims} · 图件 ${releaseReport.gate.coverage.checkedFigures}/${releaseReport.gate.coverage.requiredFigures}` : ""}`,
    ),
    h(IntegrityDetails,{report:releaseReport.integ}),
    scope &&
      h(
        "section",
        { "aria-label": "科研证据审阅", className: "mt-2 space-y-2 rounded-xl border bg-background/80 p-2.5" },
        h(
          "p",
          { className: "font-mono text-[11px] text-foreground", title: scope.version },
          "版本 " + String(scope.version || "").slice(0, 10) + " · 待归类 " + scope.pending.length,
        ),
        scope.priorVersions?.length > 0 &&
          h(
            "details",
            { className: "sciauto-disclosure" },
            h("summary", null, "历史审阅"),
            scope.priorVersions.map((r, i) => h("p", { key: i, className: "mt-1 font-mono text-[11px] text-muted-foreground" }, String(r.version || "").slice(0, 8) + " · " + r.subject + " · " + r.decision + " · " + r.reason)),
          ),
        h(
          "div",
          { className: "sciauto-form-grid" },
          h("label", { className: "sciauto-field" }, h("span", null, "审阅理由"), h("input", { "aria-label":"审阅理由", value: reason, onChange: (e) => setReason(e.target.value), className: "w-full text-xs" })),
          h(
            "label",
            { className: "sciauto-field" },
            h("span", null, "来源关系"),
            h(
              StudioSelect,
              { value: verdict, onChange: (e) => setVerdict(e.target.value), className: "w-full text-xs" },
              [["uncertain", "待判读"], ["supports", "支持"], ["contradicts", "反驳"], ["unrelated", "无关"]].map(([v, t]) => h("option", { key: v, value: v }, t)),
            ),
          ),
        ),
        scope.sources.map((row) =>
          h(
            "article",
            { key: row.id, className: "space-y-1 rounded-lg border bg-card p-2" },
            h("p", { className: "font-medium text-foreground" }, row.claim),
            h("blockquote", { className: "border-l pl-2 text-[11px] text-muted-foreground" }, row.source?.quote || "来源缺失或已换版"),
            h("small", { className: "block font-mono text-[10px] text-muted-foreground" }, [row.source?.paperId, row.source?.path || row.source?.anchor, row.source?.line || row.source?.page].filter(Boolean).join(" · ")),
            scope.decisions["claim:" + row.id]?.reason && h("p", { className: "text-[11px] text-emerald-600" }, scope.decisions["claim:" + row.id]?.reason),
            h(Button, { size: "sm", variant: "secondary", disabled: !writable || !row.source || !reason.trim() || busy, onClick: () => review("claim:" + row.id, verdict) }, "保存来源判断"),
          ),
        ),
        scope.passages.map((row) =>
          h(
            "article",
            { key: row.subject, className: "flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-card p-2" },
            h("span", null, row.text),
            h(Button, { size: "sm", variant: "outline", disabled: !writable || !reason.trim() || busy, onClick: () => review(row.subject, "excluded") }, "记录正文排除理由"),
          ),
        ),
      ),
  );
}


function useStudy({session,writable,downloads}, send) {
  const {run,reset,busy,error} = useOperation();
  const [studyId,setStudyId]=React.useState("");
  const [design,setDesign]=React.useState('{"failureCondition":"","mechanisms":[],"task":"","prediction":"","alternative":"","minimalExperiment":"","neighbours":[],"observations":[]}');
  const [study,setStudy]=React.useState(null);
  const designEdits=React.useRef(0);
  function editDesign(value) {designEdits.current++;setDesign(value);}
  function selectStudy(id) {
    if (id===studyId) return;
    reset();
    setStudyId(id);
    setStudy(null);
  }
  function studyAction(action) {
    if (!studyId || (action==="save" && !writable)) return;
    run(async signal=>{
      const editing=designEdits.current;
      const params={id:studyId,action:action==="export"?"read":action};
      if (action==="save") Object.assign(params,{study:{...JSON.parse(design),id:studyId},expectedRevision:study?.revision || 0});
      const out=await send({action:"study-record",chat:session?.id,params},signal);
      if (signal.aborted) return;
      if ((out?.study?.id ?? out?.id)!==studyId || !Number.isSafeInteger(out.revision) || out.revision<0)
        throw Error("研究记录标识或版本不符");
      if (action==="export") {
        if (out.revision !== study.revision) throw Error("研究记录已更新，请先重新读取");
        return downloadReceipt(out, studyId + "-r" + out.revision + ".json",downloads);
      }
      setStudy(out);
      if (out.study && editing===designEdits.current) setDesign(JSON.stringify(out.study,null,2));
    });
  }
  function useSource(row) {
    designEdits.current++;
    setDesign(previous=>{
      const parsed=JSON.parse(previous);
      const neighbours=(parsed.neighbours||[]).filter(n=>n.doi!==row.doi);
      return JSON.stringify({...parsed,neighbours:[...neighbours,row]},null,2);
    });
  }
  return {studyId,selectStudy,design,editDesign,study,studyAction,useSource,busy,error};
}

function StudyPanel({project,session,request,writable,record,followUp}) {
  const {studyId,selectStudy,design,editDesign,study,studyAction,useSource,busy,error}=record;
  return h("section",{className:"sciauto-rail-card space-y-2.5"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-1.5"},
      h("div",{className:"flex items-center gap-2"},
        h("span",{className:"sciauto-icon-badge"},h(TargetSvg,{className:"size-3.5"})),
        h("h2",{className:"font-semibold text-foreground"},"研究设计")),
      h("div",{className:"flex items-center gap-1"},
        h("input",{"aria-label":"研究记录 ID",placeholder:"ID (study-01)",value:studyId,
          onChange:e=>selectStudy(e.target.value),className:"w-36 font-mono text-xs"}),
        h(Button,{size:"sm",variant:"outline",disabled:busy||!studyId,onClick:()=>studyAction("read"),
          className:"rounded-full"},"读取"),
        h("button",{type:"button","aria-label":"保存设计版本",title:"保存研究设计版本",
          disabled:busy||!studyId||!writable,onClick:()=>studyAction("save"),
          className:"sciauto-icon-action text-emerald-600"},h(SaveSvg,{className:"size-3.5"})),
        study?.study&&h("button",{type:"button","aria-label":"导出已保存的研究记录",
          title:"导出已保存的研究记录 JSON",disabled:busy,onClick:()=>studyAction("export"),
          className:"sciauto-icon-action"},h(DownloadSvg,{className:"size-3.5"})))),
    notice(error),
    h(StructuredStudyDesignForm, {
      designJson: design,
      writable,
      onChangeJson: editDesign,
    }),
    project?.id &&
      session?.id &&
      h(PassageEvidence, {
        key: studyId,
        request,
        project: project.id,
        chat: session.id,
        writable,
        useSource,
      }),
    study?.study && h(StudySummary,{study,followUp}));
}

function StudySummary({study,followUp}) {
  return h(
    "div",
    { className: "space-y-1.5 rounded-xl border bg-background/80 p-2.5" },
    h("p", { className: "font-mono text-[11px] text-foreground" }, `r${study.revision} · ${study.contributionState} · ${study.support}`),
    (study.matrix || []).map((row, i) =>
      h(
        "div",
        { key: i, className: "flex flex-wrap items-center justify-between gap-1.5 text-[11px] text-muted-foreground" },
        h(
          "span",
          null,
          row.title + " · " + row.verification + " · " + (row.source ? (row.source.path || row.source.paperId) + " · " + (row.source.line || row.source.anchor) + " " + row.source.quote : ""),
        ),
        row.followupQuery && h(Button, { size: "sm", variant: "ghost", onClick: () => followUp(row.followupQuery) }, "补查原文"),
      ),
    ),
    (study.missing || []).length > 0 && h("p", { className: "text-[11px] text-amber-500" }, (study.missing || []).join(" · ")),
    Array.isArray(study.history) &&
      study.history.length > 0 &&
      h(
        "details",
        { className: "sciauto-disclosure" },
        h("summary", null, `历史修订版本 (${study.history.length})`),
        h(
          "table",
          { className: "sciauto-booktabs-table mt-1.5" },
          h("thead", null, h("tr", null, h("th", null, "修订号"), h("th", null, "状态"), h("th", null, "摘要 / 时间"))),
          h(
            "tbody",
            null,
            study.history.map((revRow, hi) =>
              h(
                "tr",
                { key: revRow.revision || hi },
                h("td", { className: "font-mono font-semibold" }, `r${revRow.revision ?? hi + 1}`),
                h("td", { className: "font-mono" }, revRow.contributionState || revRow.status || "-"),
                h("td", { className: "text-muted-foreground" }, revRow.updatedAt || revRow.task || revRow.prediction || "已归档版本"),
              ),
            ),
          ),
        ),
      ),
  );
}


// Keep the current conversation's hooks while inactive editors release their controls and PDF previews.
function KeepVisited({active,panel,...props}) {
  const visited=React.useRef(false);
  React.useLayoutEffect(()=>{if(active)visited.current=true;},[active]);
  return active || visited.current ? h(panel,{...props,active}) : null;
}

function useManuscriptTab({active,initialSubSection,tourSpotlight}) {
  const [msTab, setMsTab] = React.useState(initialSubSection === "figures" ? "figures" : "gate");
  React.useEffect(() => {
    if (!active) return;
    if (tourSpotlight === "manuscript") setMsTab("gate");
    else if (["gate","shelf","compile","figures"].includes(initialSubSection)) setMsTab(initialSubSection);
  }, [active, initialSubSection, tourSpotlight]);
  return [active ? msTab : null, setMsTab];
}

function ManuscriptScope(props) {
  const {project,session,request,writable,onInsertPrompt,onMutated,tourSpotlight,active,downloads}=props;
  const send=(args,signal)=>request("lab-resources",{project:project?.id || "",op:"r18-front",args},signal);
  const research=useResearch(send);
  const record=useStudy(props,send);
  const gate=useReleaseGate(props,send);
  const {figures, vectorCount, refreshFigures} = useFigureListing(active && project?.id, request);
  const [msTab,setMsTab]=useManuscriptTab(props);
  const totalFigureCount = figures.length + vectorCount;
  const MS_SUBTABS = [
    ["gate", "核验", CitationSealSvg],
    ["shelf", "书架", BookSvg],
    ["compile", "编译", CodeSvg],
    ["figures", `图表 (${totalFigureCount})`, ChartSvg],
  ];

  return h(
    "div",
    active ? { "data-surface": "manuscript", className: "sciauto-studio-canvas" } : {hidden:true},
    active && h(WorkspaceHeader, {title:"文稿"},
      h(AccessibleTabs, {label:"文献与定稿子套件", items:MS_SUBTABS,
        activeId:msTab, onSelect:setMsTab, itemAttribute:"data-manuscript-subtab"}),
    ),
    active && downloads && h(DownloadPanel,{queue:downloads}),
    h(KeepVisited,{downloads,active:msTab==="shelf",panel:LiteratureShelfAndReadingPanel,project,session,request,writable,onInsertPrompt}),
    h(KeepVisited,{downloads,active:msTab==="compile",panel:BibtexAndDraftCompilerPanel,manuscriptDrafts:props.manuscriptDrafts,project,session,request,writable,
      onManageEnvironment:props.onManageEnvironment,environmentView:props.environmentView}),
    msTab === "figures" && h(FigureArchiveGallery,{downloads,project,session,figures,request,writable,onInsertPrompt,onRefreshFigures:refreshFigures}),
    msTab === "gate" && h("div",{className:"space-y-3 text-xs"},
      h(ResearchPanel,{research,onInsertPrompt,downloads}),
      h(GatePanel,{project,request,tourSpotlight,writable,gate}),
      h(StudyPanel,{project,session,request,writable,record,followUp:research.followUp}),
      h("details",{className:"sciauto-disclosure space-y-2"},
        h("summary",null,"审稿回复与写作工具"),
        h(ErrorBoundary,{fallbackTitle:"写作工具加载异常"},
          h(AcademicClosuresCard,{project,session,request,writable,onInsertPrompt,onMutated})))));
}
