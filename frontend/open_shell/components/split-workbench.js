// Real Dynamic Right Split Workbench: Overview Steps, Dual-Engine Manuscript IDE + Live Inline PDF,
// Real Project Figure + Drag-Box SVG Redraw Studio, Kernel-Backed Multi-Cell Python Notebook & Embedded Terminal.
// Zero hardcoded fake papers, zero static SVG figures, zero fake boolean notebook tables, zero swallowed compile errors.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { HostTerminal } from "./sciauto-terminal.js";
import {
  StatusIdleCircleSvg,
  StatusRunningRingSvg,
  StatusDoneCircleSvg,
  CloudHostMiniSvg,
  CodeSvg,
  BookSvg,
  ChartSvg,
  TerminalSvg,
  PlaySvg,
  StopSvg,
  SaveSvg,
  PlusSvg,
  TrashSvg,
  RefreshSvg,
  DownloadSvg,
} from "./sciauto-icons.js";
import { labelIndex } from "../../ui/tex-labels.js";
import { humanizeToolName } from "../../ui/live-execution-hud.js";
import { InlineSelectionEditBar } from "../../ui/inline-selection-edit.js";
import { PdfFrame, usePreviewJob, hasPdfHeader } from "./pdf-preview.js";
import { SaveTimers } from "../../ui/save-build.js";
import { visibleOutputs, WidgetGroup } from "../../ui/notebook-widgets.js";
import { DownloadPanel, downloadArtifact } from "./project-downloads.js";
import { makeIntent } from "../api/rpc-client.js";
import { InteractiveSvgRedrawStage } from "../workspaces/images-workspace.js";
import { FigureExport, PlotOutput, useFigureDetail, usePlot } from "../workspaces/figure-io.js";
import { usePaperDirectory, readPaper, recoverPaper, rememberPaper, saveLibrary, saveDraft, saveFile, compilePaper } from "./paper-source.js";
import { draftScope, useWindowDrafts } from "../store/window-drafts.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

export function pdfPreview(rendered) {
  const pageImages = rendered?.ok !== false && Array.isArray(rendered?.pages) ? rendered.pages : [];
  const shown = pageImages.length;
  const total = rendered?.pageCount;
  const pageCount = Number.isSafeInteger(total) && total > 0 && total >= shown ? total : null;
  let label = "PDF 已生成";
  if (pageCount) label += ` · 共 ${pageCount} 页`;
  if (shown && shown !== pageCount) label += ` · 预览 ${shown} 页`;
  if (shown && !pageCount) label += " · 总页数未知";
  return {label, pageImages, pageCount};
}

export function parseCompileDiagnostics(logText = "") {
  const raw = String(logText || "");
  if (!raw.trim()) return { headlines: [], lines: [] };
  const headlines = [];
  const lineHits = [];
  const seenLines = new Set();
  for (const row of raw.split(/\r?\n/)) {
    const trimmed = row.trim();
    if (/^!\s+/.test(trimmed) && headlines.length < 4) {
      headlines.push(trimmed.replace(/^!\s+/, ""));
    }
    const texLine = trimmed.match(/^l\.(\d+)\b\s*(.*)$/);
    if (texLine) {
      const ln = Number(texLine[1]);
      if (ln > 0 && !seenLines.has(ln)) {
        seenLines.add(ln);
        lineHits.push({ line: ln, excerpt: texLine[2] || "" });
      }
      continue;
    }
    const genericLine = trimmed.match(/(?:line|第)\s*(\d+)\s*(?:行|:)?/i);
    if (genericLine && /error|错误|undefined|missing|failed/i.test(raw)) {
      const ln = Number(genericLine[1]);
      if (ln > 0 && !seenLines.has(ln)) {
        seenLines.add(ln);
        lineHits.push({ line: ln, excerpt: trimmed });
      }
    }
  }
  return { headlines, lines: lineHits };
}

function extractCompileDiagnostic(compiled) {
  const errObj = compiled?.error && typeof compiled.error === "object" ? compiled.error : null;
  const errText = errObj
    ? String(errObj.message || errObj.detail || errObj.log || "")
    : typeof compiled?.error === "string"
      ? compiled.error
      : "";
  const parts = [compiled?.log, compiled?.stderr, errText].filter((s) => typeof s === "string" && s.trim());
  const logText = parts.join("\n").trim();
  const parsed = parseCompileDiagnostics(logText);
  const explicitLine = Number(errObj?.line) || 0;
  if (explicitLine > 0 && !parsed.lines.some((x) => x.line === explicitLine)) {
    parsed.lines.unshift({
      line: explicitLine,
      excerpt: errObj?.file ? `${errObj.file}: ${errText.split(/\r?\n/)[0] || ""}` : errText.split(/\r?\n/)[0] || "",
    });
  }
  if (errText && parsed.headlines.length === 0) {
    parsed.headlines.push(errText.split(/\r?\n/)[0]);
  }
  return { logText, parsed };
}

const emptyBuild = {status:"idle", label:"待编译", elapsed:"", log:"", headlines:[], errorLines:[],
  pdfBase64:"", pageImages:[], pageCount:0};

export function OverviewStepsChecklist({ session, goals = [], livePreview = null, onOpenSplitTab }) {
  const messages = Array.isArray(session?.messages) ? session.messages : [];
  const steps = [];
  for (const msg of messages) {
    const rawTools = Array.isArray(msg.tools) ? msg.tools : msg.tool ? [msg.tool] : [];
    for (const t of rawTools) {
      let rec = null;
      try {
        rec = typeof t.value === "string" ? JSON.parse(t.value) : null;
      } catch {
        rec = null;
      }
      steps.push({
        id: t.id || `${msg.turn || "t"}-${steps.length}`,
        title: humanizeToolName(t.name, t.summary || rec?.summary || t.label || rec?.label),
        status: t.isError ? "warn" : "done",
        meta: t.duration || rec?.duration || "",
      });
    }
  }
  for (const g of goals) {
    const nodes = Array.isArray(g?.topology?.nodes) ? g.topology.nodes : [];
    for (const n of nodes) {
      steps.push({
        id: `${g.id}-${n.id}`,
        title: humanizeToolName(n.title || n.id),
        status: n.status === "done" ? "done" : n.status === "running" ? "running" : "idle",
        meta: n.status === "awaiting_human_gate" ? "待放行" : "",
      });
    }
  }
  if (livePreview) {
    steps.push({
      id: "live-preview-step",
      title: humanizeToolName(livePreview.activeTool, livePreview.focus || `正在执行步骤 ${livePreview.step || 1}`),
      status: "running",
      meta: livePreview.activeTool ? humanizeToolName(livePreview.activeTool) : "运行中",
    });
  }

  const displaySteps = steps.slice(-8);

  return h(
    "section",
    { "data-overview-steps": "true", className: "sciauto-overview-block" },
    h(
      "div",
      { className: "sciauto-overview-heading" },
      h("span", null, "执行步骤"),
      displaySteps.length > 0 &&
        h("span", { className: "font-mono text-[11px] text-muted-foreground" }, `${displaySteps.filter((s) => s.status === "done").length}/${displaySteps.length}`),
    ),
    displaySteps.length > 0
      ? h(
          "ul",
          { className: "sciauto-overview-step-list" },
          displaySteps.map((st) =>
            h(
              "li",
              { key: st.id, className: "sciauto-overview-step-row" },
              st.status === "running"
                ? h(StatusRunningRingSvg, { className: "size-3.5 shrink-0 sciauto-spin-slow text-foreground" })
                : st.status === "done"
                  ? h(StatusDoneCircleSvg, { className: "size-3.5 shrink-0 text-foreground" })
                  : h(StatusIdleCircleSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
              h("span", { className: "min-w-0 flex-1 truncate text-foreground" }, st.title),
              st.meta && h("span", { className: "shrink-0 font-mono text-[10.5px] text-muted-foreground" }, st.meta),
            ),
          ),
        )
      : h("p", { className: "px-1 py-1 text-[11px] text-muted-foreground" }, "暂无执行记录"),
    onOpenSplitTab &&
      h(
        "div",
        { className: "sciauto-overview-studios" },
        h("div", { className: "sciauto-overview-heading pt-1" }, h("span", null, "工作台")),
        h(
          "div",
          { className: "grid grid-cols-2 gap-1.5" },
          [
            ["latex", "论文", BookSvg],
            ["figure", "图表", ChartSvg],
            ["notebook", "笔记", CodeSvg],
            ["terminal", "终端", TerminalSvg],
          ].map(([tabId, lbl, IconComp]) =>
            h(
              "button",
              {
                key: tabId,
                type: "button",
                "data-open-split-studio": tabId,
                onClick: () => onOpenSplitTab(tabId),
                className: "sciauto-studio-jump-btn",
              },
              h(IconComp, { className: "size-3.5 shrink-0 text-muted-foreground" }),
              h("span", { className: "truncate" }, lbl),
            ),
          ),
        ),
      ),
  );
}

export function SplitLatexPaperStudio(props) {
  const drafts = useWindowDrafts(props.manuscriptDrafts,undefined,props.request);
  const item = props.activeArtifact;
  const artifact = item?.kind==="latex" && typeof item.content==="string" ? item : null;
  const view = draftScope(props.project,props.session,"split",artifact && [artifact.path,artifact.id]);
  const writable = props.writable!==false && props.project?.role!=="reader";
  const key = JSON.stringify([drafts.id,view,writable]);
  // Readers must neither see local text during a read nor change a writer's selection.
  return h(PaperStudio, {...props,key,writable,drafts:writable ? drafts : null,view,artifact});
}

const draftKey = "__draft__";
const artifactKey = "__artifact__";
const engineNames = {tex:"LaTeX",typ:"Typst",bib:"BibTeX"};
const defaultPath = kind => kind === "typ" ? "draft.typ" : "main.tex";
const fileKind = path => /\.bib$/i.test(path) ? "bib" : /\.typ$/i.test(path) ? "typ" : "tex";

function PaperStudio({ downloads, hideDownloads, project, session, artifact, request, writable = true, onManageEnvironment, environmentView, drafts, view }) {
  const pid = project?.id || "", chat = session?.id || "";
  const directory = usePaperDirectory(pid, request);
  const [last] = React.useState(()=>drafts?.views.get(view));
  const [key, select] = React.useState(last?.key || (artifact ? artifactKey : draftKey));
  const [kind, setKind] = React.useState(last?.kind || "tex");
  const [item, setItem] = React.useState(()=>last?.file ? {path:last.file,restore:true} : null);
  const deliverable = key === artifactKey && artifact;
  const path = item?.path || deliverable?.path || defaultPath(kind);
  const scratch = React.useMemo(()=>deliverable ? {source:deliverable.content} : !item && !chat ? {source:""} : null,
    [deliverable?.content,item,chat]);
  const scope = {project:pid,chat,kind:fileKind(path)};
  const id = draftScope(project,session,"split",key,path,deliverable?.id);
  React.useLayoutEffect(()=>{
    drafts?.views.set(view,{key,kind,file:item?.path});
  },[view,key,kind,item]);

  function choose(value) {
    if (value.startsWith("folder:")) return directory.open(value.slice(7));
    const member = directory.items.find(m=>!m.directory && m.path===value);
    if (!member && value !== draftKey && value !== artifactKey) return;
    setItem(member || null);
    select(value);
  }
  const picker = {directory,artifact,item,selected:key,choose,kind,setKind};
  return h(PaperEditor,{key:id,id,drafts,picker,scope,scratch,path,
    model:session?.model || "",request,writable,onManageEnvironment,environmentView,downloads,hideDownloads});
}

function sourceOptions({directory,artifact,item,kind},chat) {
  const options = [[draftKey,(chat ? "会话手稿" : "临时稿")+" ("+defaultPath(kind)+")"]];
  if (artifact) options.push([artifactKey,"交付稿 · "+(artifact.path || "预览")]);
  const {folder,items} = directory;
  if (folder) options.push(["folder:"+folder.split("/").slice(0,-1).join("/"),"↑ 上一级 · "+folder]);
  if (item && !items.some(m=>m.path===item.path)) options.push([item.path,item.path]);
  for (const m of items) options.push(m.directory ? ["folder:"+m.path,"进入 "+m.path+"/"] : [m.path,m.path]);
  return options;
}

function segments(items, current, change, disabled=false) {
  return h("div",{className:"sciauto-segmented"},items.map(([id,label])=>
    h("button",{key:id,type:"button","data-active":String(id===current),disabled,
      onClick:()=>{if(!disabled)change(id);},className:"sciauto-segmented-btn"},label)));
}

function PaperToolbar({downloads,picker,chat,locked,bib,mode,changeMode,build,path,submit,blocked,bibFile,retry}) {
  return h("div",{className:"sciauto-split-toolbar flex-wrap gap-1.5"},
    h("div",{className:"flex min-w-0 items-center gap-1.5"},
      h(CodeSvg,{className:"size-3.5 shrink-0 text-muted-foreground"}),
      h(StudioSelect,{"aria-label":"选择文稿源文件",disabled:locked,value:picker.selected,
        options:sourceOptions(picker,chat),onChange:e=>picker.choose(e.target.value),className:"font-mono text-xs"}),
      picker.selected === draftKey && segments([["tex","LaTeX"],["typ","Typst"]],picker.kind,picker.setKind,locked)),
    h("div",{className:"flex items-center gap-1.5 shrink-0"},
      bib && h(Button,{size:"sm",variant:bib.open?"secondary":"ghost",onClick:bib.toggle,className:"rounded-full"},"BibTeX"),
      !bibFile && segments([["split","并排"],["code","源码"],["paper","PDF"]],mode,changeMode),
      build.pdfBase64 && h(Button,{size:"sm",variant:"outline",className:"rounded-full gap-1",
        onClick:()=>downloadArtifact(downloads,path.split(/[\\/]/).at(-1).replace(/\.(tex|typ)$/i,"")+".pdf",build.pdfBase64,"application/pdf")},
        h(DownloadSvg,{className:"size-3"}),"导出 PDF"),
      !retry && h(Button,{size:"sm",variant:"default","data-compile-manuscript-btn":"true",disabled:blocked,
        onClick:submit,className:"rounded-full gap-1 px-2.5"},h(SaveSvg,{className:"size-3"}),
        bibFile ? "保存 BibTeX 文件" : build.status==="compiling" ? "编译中…" : "编译")));
}

function usePaperText(scope, picker, scratch, request, drafts, id) {
  const [state, set] = React.useState({});
  const [generation, retry] = React.useState(0);
  const {project,chat,kind} = scope;
  React.useLayoutEffect(()=>{
    if (!project || !request) return;
    const controller = new AbortController();
    const {signal} = controller;
    const draft = drafts?.get(id);
    set({unread:draft});
    async function read() {
      if (draft?.source?.wait) await draft.source.wait;
      signal.throwIfAborted();
      return readPaper(scope,picker.item,scratch,request,signal);
    }
    read().then(doc=>{
      if (signal.aborted) return;
      const restored = recoverPaper(doc,draft);
      if (draft) drafts.set(id,rememberPaper(restored,draft));
      set(restored);
    },err=>{
      if (!signal.aborted) set({error:err.message || "读取失败",unread:draft});
    });
    return ()=>controller.abort();
  },[project,chat,kind,picker.item,scratch,generation]);
  function update(patch) {
    set(prev=>{
      if (!prev.doc || prev.doc!==state.doc) return prev;
      const next={...prev,...(typeof patch==="function"?patch(prev):patch)};
      drafts?.set(id,rememberPaper(next,drafts.get(id)));
      return next;
    });
  }
  return {...state,noProject:!project,update,retry:()=>retry(n=>n+1)};
}

function useDraftWrites(doc, scope, request, writable, update) {
  const count=delta=>update(({pending=0})=>({pending:pending+delta}));
  const current = React.useRef(null);
  const [timers] = React.useState(()=>new SaveTimers());
  React.useLayoutEffect(()=>{
    if (!doc || !writable) return;
    const owner = new AbortController();
    current.current = owner;
    return ()=>{timers.clear();owner.abort();};
  },[doc,writable]);
  function write(text, automatic) {
    const {signal} = current.current;
    count(1);
    return saveDraft(doc,text,scope,request,automatic,signal).finally(()=>count(-1));
  }
  function schedule(text) {
    const {signal} = current.current;
    timers.edit(async ()=>{
      try {
        await write(text,true);
        if (!signal.aborted) update({saved:"已自动保存",errorSave:""});
      } catch (err) {
        if (!signal.aborted) update({errorSave:"自动保存失败 · "+err.message});
      }
    },false);
  }
  return {schedule,clear:()=>timers.clear(),save:text=>write(text,false)};
}

function buildFailure(log, parsed=parseCompileDiagnostics(log)) {
  const line = parsed.lines[0]?.line;
  return {...emptyBuild,status:"error",label:line ? "编译失败 · 第 "+line+" 行" : "编译失败",
    log,headlines:parsed.headlines,errorLines:parsed.lines};
}

async function paperOutput(compiled,project,send) {
  const {logText,parsed} = extractCompileDiagnostic(compiled);
  const pdfBase64 = compiled?.pdf || compiled?.pdfBase64;
  if (compiled?.ok === false || !pdfBase64)
    return {...buildFailure(logText || "未生成 PDF，请检查排版环境与源码。",parsed),issue:compiled?.error};
  if (!hasPdfHeader(pdfBase64)) throw Error("编译器返回的 PDF 格式无效");
  const rendered = await send("lab-resources",{project,op:"r18-front",
    args:{action:"render-pdf-pages",pdfBase64,maxPages:8,dpi:150}}).catch(()=>null);
  return {...emptyBuild,...pdfPreview(rendered),status:"ok",pdfBase64,log:logText};
}

function usePaperBuild(scope, state, picker, writes, writable, request, environmentView) {
  const [build, set] = React.useState(emptyBuild);
  const job = usePreviewJob(request);
  const {doc,text,update} = state;
  const bibFile = scope.kind==="bib";
  const busy = build.status==="compiling";
  function reset() {
    job.cancel();
    set(emptyBuild);
  }
  React.useLayoutEffect(()=>{reset();},[doc,writable]);
  function submit() {
    if (!doc || !writable || busy || state.savingBib || state.libraryConflict || state.bib !== (doc.bib?.source || "")) return;
    writes.clear();
    const started = Date.now();
    function finish(result) {
      set({...result,elapsed:Math.max(0.1,Math.round((Date.now()-started)/100)/10)+"s"});
    }
    return job.run(async (send,signal)=>{
      set({...emptyBuild,status:"compiling",label:bibFile?"保存中…":"编译中…"});
      let rev;
      if (doc.item) await saveFile(doc,text,scope.project,send,picker.directory.update);
      else if (doc.rev != null) rev = await writes.save(text);
      signal.throwIfAborted();
      if (doc.item || rev != null) update({saved:"已保存",errorSave:""});
      if (bibFile) return set(emptyBuild);
      const output = await compilePaper(scope,text,rev,send);
      const result = await paperOutput(output,scope.project,send);
      if (!signal.aborted) finish({...result,
        failure:compilerFailure(result.issue,scope.kind,scope.project,environmentView)});
    },err=>{
      const log = err.log || err.message || "请求失败";
      if (bibFile) { update({errorSave:log});set(emptyBuild); }
      else finish(buildFailure(log));
    });
  }
  return {build,submit,reset,busy};
}

function useLibrary(state,scope,request,writable,job) {
  const [open,toggle] = React.useState(false);
  const {doc,bib,update} = state;
  const save = usePreviewJob(request);
  React.useLayoutEffect(()=>{
    save.cancel();
    if (doc) {
      update({savingBib:false});
      toggle(!!state.libraryConflict || bib!==(doc.bib?.source || ""));
    }
  },[doc,writable]);
  if (!doc?.bib && !state.libraryConflict) return null;
  const dirty = state.libraryConflict || bib!==doc.bib.source;
  function submit(event) {
    event.preventDefault();
    if (!writable || !dirty || state.libraryConflict || state.savingBib || job.busy) return;
    return save.run(async send=>{
      update({savingBib:true});
      await saveLibrary(doc.bib,bib,scope,send);
      update({savingBib:false,bibMessage:"工程参考库已保存",bibProblem:""});
    },err=>update({savingBib:false,bibProblem:"参考库保存失败 · "+err.message}));
  }
  function change(e) {
    if (!writable || state.libraryConflict || state.savingBib || job.busy) return;
    job.reset();
    update({bib:e.target.value,bibProblem:"",bibMessage:""});
  }
  function undo() {
    update({bib:doc.bib?.source || "",bibProblem:"",bibMessage:"",libraryConflict:false});
  }
  return {open,toggle:()=>toggle(v=>!v),dirty,submit,change,undo};
}

function LibraryPanel({state,library,disabled}) {
  const locked = disabled || state.savingBib;
  return h("form",{onSubmit:library.submit,className:"space-y-1.5 border-b p-2.5 text-xs"},
    h("div",{className:"flex items-center justify-between"},
      h("strong",null,"工程参考库 · "+(state.doc.bib?.workspace?.path || "BibTeX")),
      h(Button,{type:"submit",size:"sm",variant:"secondary",disabled:locked||!library.dirty||state.libraryConflict,className:"rounded-full"},"保存 BibTeX")),
    h("textarea",{"aria-label":"分屏 BibTeX 源码",rows:4,disabled:locked,readOnly:state.libraryConflict,value:state.bib,
      onChange:library.change,placeholder:"粘贴 BibTeX 条目",className:"w-full font-mono text-xs"}),
    h("span",{role:state.bibProblem?"alert":"status"},state.bibProblem || state.bibMessage ||
      "如需参与排版，请在文稿工作台将参考库加入文稿包。"));
}

function PaperStatus({state, directory, scratch, dirty, library, writable, undo, busy}) {
  const {doc,error,errorSave,saved} = state;
  let message = saved;
  if (scratch) message = "仅预览当前源码，关闭后不会保存。";
  if (doc?.item && !saved) message = "保存至工程文件，单文件预览不使用会话文稿包。";
  if (dirty) message = "有未保存的修改，仅在当前窗口保留。";
  if (library?.dirty) message = "BibTeX 未保存，请先保存或撤销修改。";
  if (!writable) message = "只读模式";
  if (!doc) message = state.noProject ? "请先选择工程。" : "正在读取文稿…";
  const conflict = state.sourceConflict || state.libraryConflict;
  const problem = conflict ? "版本或绑定已更新，未保存的内容仅供复制，请核对后撤销修改。" : error || errorSave || directory.problem;
  if (!problem && !message) return null;
  return h("div",{role:problem?"alert":"status",className:"flex items-center gap-2 border-b px-3 py-1 text-xs"},
    problem || message,
    (error || directory.problem) && h(Button,{size:"sm",variant:"ghost",onClick:error?state.retry:directory.retry},"重新读取"),
    library?.dirty && !busy && h(Button,{size:"sm",variant:"ghost",onClick:library.undo},"撤销参考库修改"),
    dirty && !busy && h(Button,{size:"sm",variant:"ghost",onClick:undo},"撤销源码修改"));
}

function PaperLabels({path,code,jump}) {
  const {issues} = React.useMemo(()=>labelIndex(path,code,{}),[path,code]);
  if (!issues.length) return null;
  return h("div",{"data-tex-label-diagnostics":"true",className:"flex flex-wrap items-center gap-1.5 border-b px-3 py-1.5 text-[11px] sciauto-banner-warn"},
    h("strong",null,"引用标签诊断 ("+issues.length+")"),
    issues.map(iss=>{
      const line=iss.locations?.[0]?.line || 1;
      return h("button",{key:iss.type+":"+iss.key,type:"button",onClick:()=>jump(line),className:"sciauto-chip cursor-pointer font-mono"},
        (iss.type==="missing" ? "缺失引用" : "重复标签")+" "+iss.key+" (第 "+line+" 行)");
    }));
}

function PaperCode({code,kind,input,active,jump,change,disabled,readOnly}) {
  const lines = React.useMemo(()=>code.split(/\r?\n/),[code]);
  return h("div",{className:"sciauto-latex-code-pane"},
    h("div",{"aria-hidden":"true",className:"sciauto-line-gutter"},
      lines.map((_,i)=>h("span",{key:i,onClick:()=>jump(i+1),
        className:active===i+1?"font-bold text-destructive cursor-pointer":"cursor-pointer"},String(i+1)))),
    h("textarea",{ref:el=>{input.current=el;},"aria-label":engineNames[kind]+" 源码编辑器",
      spellCheck:false,disabled,readOnly,value:code,onChange:e=>change(e.target.value),
      placeholder:"在此输入 "+engineNames[kind]+" 源码",className:"sciauto-latex-textarea"}));
}

function missingCompiler(issue) {
  const text = typeof issue==="string" ? issue : issue?.message;
  return /^缺少排版工具 (xelatex|typst)$/.exec(text)?.[1];
}

// Match only the exact pre-metadata driver errors. Source logs may themselves mention Docker or TeX.
function dependencyTarget(issue) {
  if (!issue || issue.line) return;
  if (issue.dependency) return issue.dependency;
  if (missingCompiler(issue)) return "tex_typst";
  const text = typeof issue==="string" ? issue : issue.message;
  if (/^(?:本机未安装 Docker\/容器 CLI（|内核执行未确认 · 本机 Docker 未能创建固定镜像的科研容器)/.test(text)) return "docker";
}

// Capture the last started probe at failure, even if the editor is hidden until after the check.
export function compilerFailure(issue,kind,project,view) {
  if (!view || dependencyTarget(issue)!=="tex_typst") return;
  const tool = {tex:"xelatex",typ:"typst"}[kind];
  const missing = missingCompiler(issue);
  if (tool && (!missing || missing===tool)) return {tool,project,view,sequence:view.snapshot().probeSequence};
}

function compilerReady(failure,probe) {
  if (!probe || probe.project!==failure.project || probe.sequence<=failure.sequence) return false;
  const parts = probe.doctor.checks.find(check=>check.id==="tex_typst")?.components;
  return parts?.some(part=>part.id===failure.tool && part.ok===true);
}

const idleView = {subscribe:()=>{},snapshot:()=>null};

export function useCompilerRetry(failure,view,retry) {
  const source = retry && failure && failure.view===view ? view : idleView;
  const probe = React.useSyncExternalStore(source.subscribe,source.snapshot)?.probe;
  const live = React.useRef(null);
  React.useLayoutEffect(()=>{
    live.current = probe;
    return ()=>{live.current=null;};
  },[probe,failure]);
  if (!compilerReady(failure,probe)) return null;
  function submit() {
    if (live.current!==probe || view.snapshot().probe!==probe) return;
    live.current=null;
    retry();
  }
  return h("div",{role:"status",className:"flex flex-wrap items-center justify-between gap-2 rounded-lg px-3 py-1.5 text-xs sciauto-banner-ok"},
    h("span",null,(failure.tool==="typst" ? "Typst" : "XeLaTeX")+" 已就绪"),
    h(Button,{type:"button",size:"sm","data-retry-compile":failure.tool,onClick:submit},"重新编译"));
}

export function DependencyAction({issue,onManageEnvironment}) {
  if (!onManageEnvironment) return null;
  const target=dependencyTarget(issue);
  if (target!=="tex_typst" && target!=="docker") return null;
  return h(Button,{type:"button",size:"sm",variant:"outline","data-manage-dependency":target,
    onClick:()=>onManageEnvironment(target)},target==="docker" ? "检查 Docker 环境" : "管理排版环境");
}

function PaperPreview({build,jump,onManageEnvironment}) {
  const label = "学术文稿在线 PDF 预览";
  if (build.pageImages.length) return h("div",{"data-inline-pdf-viewer":"true","aria-label":label,className:"sciauto-pdf-pages-stack"},
    build.pageImages.map((png,i)=>h("img",{key:i,src:"data:image/png;base64,"+png,
      alt:"PDF 第 "+(i+1)+" 页",className:"sciauto-pdf-page-img"})));
  if (build.pdfBase64) return h(PdfFrame,{"data-inline-pdf-viewer":"true",title:label,source:build.pdfBase64,"aria-label":label});
  if (build.status==="error") return h("div",{role:"alert","data-compile-error-panel":"true",
    className:"w-full space-y-2.5 rounded-xl border p-3.5 text-xs sciauto-banner-error"},
    h("strong",{className:"block text-sm"},build.label),
    h(DependencyAction,{issue:build.issue,onManageEnvironment}),
    build.headlines.map((msg,i)=>h("div",{key:i,className:"font-mono text-[11px]"},"! "+msg)),
    build.errorLines.map(hit=>h("button",{key:"line"+hit.line,type:"button",onClick:()=>jump(hit.line),
      className:"sciauto-chip sciauto-diag-jump-chip cursor-pointer font-mono"},
      "定位至第 "+hit.line+" 行 "+(hit.excerpt || "").slice(0,28))),
    h("pre",{className:"sciauto-code-block max-h-72 whitespace-pre-wrap font-mono text-[11px]"},build.log));
  return h("div",{className:"sciauto-subtle-box w-full space-y-1.5 p-4 text-center text-xs text-muted-foreground"},
    build.status==="compiling" ? "正在编译 PDF…" : "选择文稿或输入源码，点击「编译」查看 PDF。");
}

function PaperOutput({build,jump,onManageEnvironment,retry}) {
  if (retry) return h("div",{className:"sciauto-latex-paper-wrap"},retry);
  const led = {ok:"sciauto-led-ok",error:"sciauto-led-danger",compiling:"sciauto-led-warn",idle:"sciauto-led-idle"};
  return h("div",{className:"sciauto-latex-paper-wrap"},
    h(PaperPreview,{build,jump,onManageEnvironment}),
    h("div",{"data-compile-status-pill":"true",className:"sciauto-floating-compile-pill"},
      h("span",{className:"sciauto-led "+led[build.status]}),
      h("span",null,build.elapsed?build.label+" · "+build.elapsed:build.label)));
}

function useJump(code,mode,changeMode,build) {
  const input = React.useRef(null);
  const [active,mark] = React.useState(0);
  React.useLayoutEffect(()=>mark(build.errorLines[0]?.line || 0),[build]);
  const pending = React.useRef(null);
  function focusLine() {
    const line = pending.current;
    if (!line || !input.current) return;
    pending.current = null;
    const rows = code.split("\n");
    const start = rows.slice(0,line-1).reduce((n,row)=>n+row.length+1,0);
    input.current.focus?.();
    input.current.setSelectionRange?.(start,start+(rows[line-1]?.length || 0));
  }
  React.useLayoutEffect(focusLine);
  function jump(line) {
    pending.current = line;
    if (mode==="paper") changeMode("split");
    else focusLine();
    mark(line);
  }
  return {input,active,jump};
}

function PaperEditor({downloads,hideDownloads,picker,scope,scratch,path,model,request,writable,onManageEnvironment,environmentView,drafts,id}) {
  const state = usePaperText(scope,picker,scratch,request,drafts,id);
  const {doc,text="",update} = state;
  const {kind,project,chat} = scope;
  const canSave = writable && !state.sourceConflict;
  const writes = useDraftWrites(doc,scope,request,canSave,update);
  const job = usePaperBuild(scope,state,picker,writes,canSave,request,environmentView);
  const library = useLibrary(state,scope,request,writable,job);
  const bibFile = kind==="bib";
  const [mode,changeMode] = React.useState(bibFile ? "code" : "split");
  const cursor = useJump(text,mode,changeMode,job.build);
  const dirty = doc && (state.sourceConflict || text!==doc.source);
  const busy = job.busy || state.savingBib;
  const disabled = !project || !doc || !writable;
  const locked = !!(state.pending || state.errorSave || busy);
  const blocked = !!(disabled || state.sourceConflict || busy || library?.dirty);
  const retry = useCompilerRetry(job.build.failure,environmentView,!blocked && job.submit);
  function change(value) {
    if (disabled || !canSave || (job.busy && doc.item)) return;
    job.reset();
    update({text:value,saved:""});
    if (doc.rev != null) writes.schedule(value);
  }
  function undo() {
    writes.clear();
    job.reset();
    update({text:doc.source,saved:"",errorSave:"",sourceConflict:false});
  }
  return h("section",{"data-split-latex-studio":"true",className:"sciauto-split-studio"},
    h(PaperToolbar,{downloads,picker,chat,locked,bib:library,mode,changeMode,build:job.build,path,submit:job.submit,blocked,bibFile,retry}),
    downloads && !hideDownloads && h(DownloadPanel,{queue:downloads}),
    h(PaperStatus,{state,directory:picker.directory,scratch,dirty,library,writable,undo,busy:busy || state.pending}),
    state.unread && h("div",{className:"space-y-1.5 p-2.5 text-xs"},"未保存的修改仅供复制，重新读取后可核对。",
      [state.unread.source,state.unread.library].map((field,index)=>field && h("textarea",{key:index,readOnly:true,
        "aria-label":index?"未保存的参考库":"未保存的源码",value:field.text,className:"w-full font-mono text-xs"}))),
    kind==="tex" && h(PaperLabels,{path,code:text,jump:cursor.jump}),
    library?.open && h(LibraryPanel,{state,library,disabled:disabled||job.busy}),
    mode!=="paper" && !bibFile && h(InlineSelectionEditBar,{
      projectId:project,chatId:chat,modelId:model,filePath:path,value:text,textareaRef:cursor.input,
      diagnostic:job.build.headlines[0] || "",writable:!disabled && canSave && !busy,request,onChangeValue:change}),
    mode==="code" && job.build.status==="error" && (retry || h(PaperPreview,{build:job.build,jump:cursor.jump,onManageEnvironment})),
    h("div",{"data-latex-layout":mode,className:"sciauto-latex-split"},
      mode!=="paper" && h(PaperCode,{...cursor,kind,code:text,change,readOnly:state.sourceConflict,disabled:disabled || !!(job.busy && doc?.item)}),
      mode!=="code" && h(PaperOutput,{build:job.build,jump:cursor.jump,onManageEnvironment,retry})));
}

export function SplitFigureStudio(props) {
  const pid=props.project?.id, cid=props.session?.id;
  const preferred=props.activeArtifact?.kind==="figure" ? props.activeArtifact.path : "";
  return h(FigureBrowser,{...props,key:JSON.stringify([pid,cid,preferred]),pid,cid,preferred});
}

const imagePath=/\.(svg|png|jpe?g|webp)$/i;
function figureFiles(entries,folder) {
  const files=[],folders=[];
  for (const row of entries) {
    const path=row.path || (folder ? folder+"/" : "")+row.name;
    if (row.directory || row.isDir || row.kind==="directory") folders.push(path);
    else if (imagePath.test(path)) files.push({id:path,title:path,diskItem:{...row,path},isDiskSvg:/\.svg$/i.test(path)});
  }
  return {files,folders};
}

function figureList(result,kind,errors) {
  const rows=result.value?.items || result.value;
  if (Array.isArray(rows)) return rows;
  errors.push(kind+" · "+(result.reason?.message || "无法读取列表"));
  return [];
}

async function loadFigures(project,folder,request,signal) {
  const [vec,images,disk]=await Promise.allSettled([
    request("vectors",{project},signal),request("image-gallery",{project},signal),
    request("members",{project,path:folder},signal)
  ]);
  const errors=[];
  const {files,folders}=figureFiles(figureList(disk,"工程文件",errors),folder);
  const items=new Map();
  for (const item of figureList(vec,"矢量图",errors)) if(item?.id) items.set(item.id,{...item,isVector:true});
  for (const row of figureList(images,"图库",errors)) {
    const id=row?.id || row?.intent;
    if (id && !items.has(id) && (!row.state || row.state==="ready")) items.set(id,{...row,id});
  }
  for (const item of files) items.set(item.id,item);
  return {items:[...items.values()],folders,error:errors.join(" · ")};
}

function useFigureList(pid,request,preferred) {
  const [folder,open]=React.useState(()=>preferred?.split("/").slice(0,-1).join("/") || "");
  const [list,set]=React.useState(null);
  const [choice,select]=React.useState(preferred);
  const [refresh,reload]=React.useState(0);
  React.useLayoutEffect(()=>{
    if (!pid || !request) return;
    const controller=new AbortController();
    const {signal}=controller;
    set(null);
    loadFigures(pid,folder,request,signal).then(result=>{
      if (!signal.aborted) set(result);
    },err=>{if(!signal.aborted)set({items:[],folders:[],error:err.message});});
    return ()=>controller.abort();
  },[pid,folder,request,refresh]);
  const item=list?.items.find(it=>it.id===choice) || list?.items[0];
  function choose(value) {
    if (!value.startsWith("folder:")) return select(value);
    select("");
    open(value.slice(7));
  }
  function update(next) {
    set(prev=>({...prev,items:prev.items.map(it=>it===item?next:it)}));
  }
  return {list,item,folder,choose,update,retry:()=>reload(n=>n+1)};
}

function FigurePicker({gallery,busy}) {
  const {list,folder,item,choose}=gallery;
  const options=(list?.items || []).map(it=>[it.id,it.title || it.prompt || it.id]);
  if (folder) options.push(["folder:"+folder.split("/").slice(0,-1).join("/"),"↑ 上一级 · "+folder]);
  for (const dir of list?.folders || []) options.push(["folder:"+dir,"进入 "+dir+"/"]);
  return h("div",{className:"flex min-w-0 items-center gap-2"},
    h(ChartSvg,{className:"size-3.5 shrink-0 text-muted-foreground"}),
    options.length ? h(StudioSelect,{"aria-label":"选择工程图件",value:item?.id || "",options,disabled:busy,
      onChange:e=>choose(e.target.value),className:"font-mono text-xs",placeholder:folder || "选择图件"}) :
      h("span",{className:"truncate font-mono text-xs text-muted-foreground"},"工程图库"),
    h(Button,{size:"sm",variant:"ghost","aria-label":"刷新图库",onClick:gallery.retry,disabled:busy},h(RefreshSvg,{className:"size-3"})));
}

function FigureScript({downloads,pid,cid,model,code,change,disabled,request,plot}) {
  return h("div",{className:"flex min-h-0 flex-1 flex-col"},
    h(InlineSelectionEditBar,{projectId:pid,chatId:cid,modelId:model,filePath:"plot_figure.py",value:code,
      writable:!disabled,request,onChangeValue:change}),
    !cid && h("span",{role:"status"},"请先打开会话再运行绘图脚本。"),
    h("div",{className:"sciauto-latex-code-pane flex-1"},
      h("div",{"aria-hidden":"true",className:"sciauto-line-gutter"},
        code.split(/\r?\n/).map((_,i)=>h("span",{key:i},String(i+1)))),
      h("textarea",{"aria-label":"Python 绘图脚本源码",spellCheck:false,disabled,value:code,
        onChange:e=>change(e.target.value),placeholder:"使用 matplotlib.pyplot 绘图并调用 plt.show()。",className:"sciauto-latex-textarea"})),
    h(PlotOutput,{plot,downloads}));
}

function FigureBrowser({downloads,hideDownloads,pid,cid,preferred,project,session,request,writable=true,onInsertPrompt}) {
  const [mode,switchMode]=React.useState("figure");
  const gallery=useFigureList(pid,request,preferred);
  const {item,list}=gallery;
  const {detail,error,confirm}=useFigureDetail(pid,item,request);
  const [drafts,setDrafts]=React.useState(()=>new Map());
  const plot=usePlot(pid,cid,request,writable);
  const id=item?.id || "";
  const code=drafts.get(id) ?? detail?.source ?? "";
  const disabled=!writable || !!plot.busy;
  React.useLayoutEffect(()=>plot.clear(),[id]);
  const change=value=>{
    if (disabled) return;
    setDrafts(prev=>new Map(prev).set(id,value));
    plot.clear();
  };
  return h("section",{"data-split-figure-studio":"true",className:"sciauto-split-studio"},
    h("div",{className:"sciauto-split-toolbar"},
      h(FigurePicker,{gallery,busy:!!plot.busy}),
      h("div",{className:"flex items-center gap-1.5"},
        mode==="code" ? h(Button,{size:"sm",variant:"default",className:"rounded-full gap-1",
          disabled:disabled || !cid || !pid || !code.trim(),onClick:()=>plot.run(code)},
          h(PlaySvg,{className:"size-3"}),plot.busy?"运行中…":"运行脚本") :
          h(FigureExport,{downloads,key:JSON.stringify([id,detail?.version]),item,detail,project:pid,request}),
        h("div",{"data-figure-mode-toggle":"true"},
          segments([["figure","Figure"],["code","Code"]],mode,switchMode,!!plot.busy)))),
    downloads && !hideDownloads && h(DownloadPanel,{queue:downloads}),
    list?.error && h("p",{role:"alert",className:"sciauto-banner-error text-xs"},list.error),
    error && h("p",{role:"alert",className:"sciauto-banner-error text-xs"},error),
    mode==="code" ? h(FigureScript,{downloads,key:id,pid,cid,model:session?.model,code,change,disabled,request,plot}) :
      h(InteractiveSvgRedrawStage,{key:id,project,session,figureItem:item,record:detail,
        svgText:detail?.svg,imageSrc:detail?.src,version:detail?.version,writable:writable && !!detail,
        request,onInsertPrompt,onRedrawn:result=>gallery.update(confirm(result))}));
}

function renderCellOutputItem(out, idx) {
  if (!out) return null;
  if (out.output_type === "error") {
    const trace = Array.isArray(out.traceback) ? out.traceback.join("\n") : "";
    return h(
      "pre",
      { key: idx, role: "alert", className: "sciauto-code-block whitespace-pre-wrap text-destructive" },
      `${out.ename || "Error"}: ${out.evalue || ""}${trace ? `\n${trace}` : ""}`,
    );
  }
  const png = out.data?.["image/png"];
  if (png) {
    return h("img", {
      key: idx,
      src: `data:image/png;base64,${Array.isArray(png) ? png.join("") : png}`,
      alt: "Notebook 图表输出",
      className: "max-w-full rounded-lg border",
    });
  }
  const svg = out.data?.["image/svg+xml"];
  if (svg) {
    const svgText = Array.isArray(svg) ? svg.join("") : String(svg);
    return h("img", {
      key: idx,
      src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svgText)}`,
      alt: "Notebook 矢量输出",
      className: "max-w-full rounded-lg border",
    });
  }
  const rawText = out.text ?? out.data?.["text/plain"] ?? "";
  const textStr = Array.isArray(rawText) ? rawText.join("") : String(rawText);
  if (!textStr) return null;
  return h("pre", { key: idx, className: "sciauto-code-block whitespace-pre-wrap font-mono text-[11px]" }, textStr);
}

function cellCode(cell) {
  return Array.isArray(cell.source) ? cell.source.join("") : String(cell.source ?? "");
}

function runEvent(res,args) {
  if (!Array.isArray(res?.events)) return;
  return res.events.find(row=>row?.id===args.intent && row.cell===args.cell);
}

function unconfirmedRun(res,args,view) {
  const event=runEvent(res,args);
  const result=event?.result;
  if (result?.status!=="unconfirmed") return;
  if (!view || dependencyTarget(result)!=="docker" || res.active || res.executing) return result;
  return {...result,recovery:interruptedCell(res,event,view)};
}

function interruptedCell(res,event,view) {
  const cell=res.cells?.find(c=>c.id===event.cell);
  if (!cell || !Number.isSafeInteger(res.revision)) return;
  const source=cellCode(cell);
  if (event.source!=null && event.source!==source) return;
  return {view,cell,source,sequence:view.snapshot().imageSequence};
}

function imageReady(image,project,recovery) {
  return image?.ready && image.project===project && image.sequence>recovery.sequence;
}

function currentRecovery(issue,view,drafts) {
  const recovery=issue?.recovery;
  if (recovery && recovery.view===view && drafts[recovery.cell.id]===recovery.source) return recovery;
}

function useNotebookRecovery(issue,view,project,writable,drafts,run) {
  const recovery=currentRecovery(issue,view,drafts);
  const source=recovery ? view : idleView;
  const image=React.useSyncExternalStore(source.subscribe,source.snapshot)?.image;
  const ready=writable && imageReady(image,project,recovery);
  const cell=recovery?.cell;
  const review=useCellReview(ready ? image : null,source,()=>run(cell));
  return ready ? {cell,...review} : {cell};
}

function useCellReview(image,view,run) {
  const [reviewed,review]=React.useState(null);
  const input=React.useRef(null);
  const live=React.useRef(null);
  React.useLayoutEffect(()=>{
    live.current=image;
    review(null);
    return ()=>{live.current=null;};
  },[image]);
  function inspect() {
    review(image);
    input.current?.focus?.();
    input.current?.scrollIntoView?.({block:"center"});
  }
  function confirm() {
    if (live.current!==image || view.snapshot().image!==image) return;
    live.current=null;
    return run();
  }
  return {input,inspect,confirm:reviewed===image ? confirm : null};
}

function NotebookNotice({issue,recovery,cells,onManageEnvironment}) {
  const layout="mx-3 mt-2 rounded-lg px-2.5 py-1.5 text-xs flex flex-wrap items-center justify-between gap-2 ";
  if (recovery.inspect) {
    const number=cells.indexOf(recovery.cell)+1;
    return h("div",{role:"status",className:layout+"sciauto-banner-ok"},
      "科学镜像已就绪。上次执行未确认，尚未重新运行。",
      h(Button,{size:"sm",type:"button","data-review-nb-cell":recovery.cell.id,onClick:recovery.inspect},
        "核对第 "+number+" 个单元"));
  }
  return h("div",{role:"alert",className:layout+"sciauto-banner-error"},
    h("span",null,issue.message || "内核执行未确认，请先检查运行状态。",
      recovery.cell && " 请在 Docker 环境中点击「检查科学镜像」。"),
    h(DependencyAction,{issue,onManageEnvironment}));
}

export function SplitNotebookStudio(props) {
  return h(NotebookStudio,{...props,key:props.project?.id});
}

function NotebookStudio({ project, session, request, writable = true, onInsertPrompt, onManageEnvironment, environmentView }) {
  const [nbState, setNbState] = React.useState({
    revision: 0,
    epoch: "",
    cells: [],
    events: [],
    active: null,
    ipynbFiles: [],
    activeFile: "",
  });
  const [drafts, setDrafts] = React.useState({});
  const [busyOp, setBusyOp] = React.useState("");
  const [issue, setIssue] = React.useState(null);
  const [savedMsg, setSavedMsg] = React.useState("");
  const activeIntentRef = React.useRef("");
  const live = React.useRef(true);
  React.useLayoutEffect(()=>{
    live.current=true;
    return ()=>{live.current=false;};
  },[]);

  const pid = project?.id || "";

  const applyNbResponse = React.useCallback((res, replaceDrafts = false) => {
    if (!res) return;
    const cells = Array.isArray(res.cells) ? res.cells : [];
    setNbState((prev) => ({
      revision: Number(res.revision || 0),
      epoch: res.epoch || "",
      cells,
      events: Array.isArray(res.events) ? res.events : [],
      active: res.active || null,
      ipynbFiles: Array.isArray(res.ipynbFiles) ? res.ipynbFiles : prev.ipynbFiles || [],
      activeFile: typeof res.activeFile === "string" ? res.activeFile : prev.activeFile || "",
    }));
    setDrafts((prev) => {
      if (replaceDrafts) {
        const fresh = {};
        for (const c of cells) {
          fresh[c.id] = cellCode(c);
        }
        return fresh;
      }
      const validIds = new Set(cells.map((c) => c.id));
      const next = {};
      for (const [k, v] of Object.entries(prev)) {
        if (validIds.has(k)) next[k] = v;
      }
      for (const c of cells) {
        const src = cellCode(c);
        if (!(c.id in next) || next[c.id] === src) next[c.id] = src;
      }
      return next;
    });
  }, []);

  const callNb = React.useCallback(
    async (op, args = {}) => {
      if (!pid || !request) return null;
      setBusyOp(op);
      setIssue(null);
      setSavedMsg("");
      try {
        const res = await request("notebook", { project: pid, op, args });
        if (!live.current) return null;
        applyNbResponse(res, op === "load-file");
        const failed = op==="run" && unconfirmedRun(res,args,environmentView);
        if (failed) {
          setIssue(failed);
          return null;
        }
        if (op === "save") setSavedMsg(res?.file ? `已同步保存至 ${res.file}` : "已保存至工程 .ipynb 文件");
        if (op === "load-file" && res?.activeFile) setSavedMsg(`已载入工程笔记本 ${res.activeFile}`);
        return res;
      } catch (err) {
        setIssue({message:err?.message || `Notebook ${op} 执行失败`});
        return null;
      } finally {
        setBusyOp("");
      }
    },
    [pid, request, applyNbResponse, environmentView],
  );

  React.useEffect(() => {
    setDrafts({});
    setNbState({ revision: 0, epoch: "", cells: [], events: [], active: null, ipynbFiles: [], activeFile: "" });
    if (pid && request) {
      callNb("open", {});
    }
  }, [pid, request]);

  const running=React.useRef(false);
  async function runCells(cells) {
    if (!writable || busyOp || running.current) return;
    running.current=true;
    try { await executeCells(cells); }
    finally { running.current=false; }
  }
  async function executeCells(cells) {
    let rev = nbState.revision;
    for (const [index,cell] of cells.entries()) {
      const orig = cellCode(cell);
      const src = drafts[cell.id] ?? orig;
      if (src !== orig) {
        const edited = await callNb("edit", { revision: rev, cell: cell.id, code: src });
        if (!edited) break;
        rev = Number(edited.revision ?? rev);
      }
      const args={revision:rev,cell:cell.id,intent:makeIntent()};
      activeIntentRef.current = args.intent;
      const res = await callNb("run",args);
      if (!res) break;
      if (index+1<cells.length && runEvent(res,args)?.result?.status!=="ok") {
        setIssue({message:"当前单元未确认成功，已停止后续单元。请核对执行记录。"});
        break;
      }
      rev = Number(res.revision ?? rev);
    }
  }

  const recovery=useNotebookRecovery(issue,environmentView,pid,writable && !busyOp,drafts,cell=>runCells([cell]));
  function updateDraft(cell,code) {
    if (issue?.recovery?.cell===cell) setIssue(null);
    setDrafts(prev=>({...prev,[cell.id]:code}));
  }

  return h(
    "section",
    { "data-split-notebook-studio": "true", className: "sciauto-split-studio" },
    h(
      "div",
      { className: "sciauto-split-toolbar flex-wrap gap-1.5" },
      h(
        "div",
        { className: "flex min-w-0 flex-wrap items-center gap-2" },
        h(CodeSvg, { className: "size-3.5 shrink-0 text-muted-foreground" }),
        h("span", { className: "font-mono text-xs font-medium text-foreground" }, "交互笔记本"),
        pid &&
          (nbState.ipynbFiles?.length > 0 || nbState.activeFile) &&
          h(
            StudioSelect,
            {
              "data-nb-file-picker": "true",
              "aria-label": "选择工程笔记本文件",
              value: nbState.activeFile || "",
              disabled: Boolean(busyOp) || !writable,
              onChange: (e) => {
                const targetPath = e.target.value;
                if (targetPath) callNb("load-file", { path: targetPath });
              },
              className: "font-mono text-xs",
            },
            !nbState.activeFile && h("option", { value: "" }, "选择工程 .ipynb 文件…"),
            ...(nbState.ipynbFiles || []).map((fp) => h("option", { key: fp, value: fp }, fp)),
          ),
        h(
          "span",
          { className: "sciauto-host-tag font-mono" },
          nbState.epoch ? `内核在线 · rev ${nbState.revision}` : pid ? "待连接内核" : "未选工程",
        ),
      ),
      pid &&
        h(
          "div",
          { className: "flex flex-wrap items-center gap-1" },
          h(
            Button,
            {
              size: "sm",
              variant: "outline",
              disabled: Boolean(busyOp) || !writable,
              onClick: () => callNb("add", { revision: nbState.revision, code: "" }),
              className: "rounded-full gap-1",
            },
            h(PlusSvg, { className: "size-3" }),
            "加单元",
          ),
          nbState.cells.length > 0 &&
            h(
              Button,
              {
                size: "sm",
                variant: "default",
                disabled: Boolean(busyOp || recovery.cell) || !writable,
                onClick: () => !recovery.cell && runCells(nbState.cells),
                className: "rounded-full gap-1",
              },
              h(PlaySvg, { className: "size-3" }),
              "全部运行",
            ),
          busyOp === "run" &&
            h(
              Button,
              {
                size: "sm",
                variant: "secondary",
                onClick: () => request?.("notebook", { project: pid, op: "stop", args: { intent: activeIntentRef.current || nbState.active || "" } }),
                className: "rounded-full gap-1",
              },
              h(StopSvg, { className: "size-3" }),
              "中断",
            ),
          h(
            Button,
            {
              size: "sm",
              variant: "ghost",
              disabled: Boolean(busyOp) || !writable,
              onClick: () => callNb("restart", { revision: nbState.revision }),
              "aria-label": "重启 Python 内核",
              "data-sciauto-tip": "重启 Python 内核",
              className: "rounded-full",
            },
            h(RefreshSvg, { className: "size-3" }),
          ),
          h(
            Button,
            {
              size: "sm",
              variant: "secondary",
              disabled: Boolean(busyOp) || !writable,
              onClick: () => callNb("save", { revision: nbState.revision }),
              className: "rounded-full gap-1",
            },
            h(SaveSvg, { className: "size-3" }),
            "保存",
          ),
        ),
    ),
    issue && h(NotebookNotice,{issue,recovery,cells:nbState.cells,onManageEnvironment}),
    savedMsg && h("p", { role: "status", className: "mx-3 mt-2 rounded-lg px-2.5 py-1.5 text-xs sciauto-banner-ok" }, savedMsg),
    h(
      "div",
      { className: "sciauto-notebook-scroll" },
      !pid
        ? h("p", { className: "p-4 text-center text-xs text-muted-foreground" }, "请先在左侧选择科研项目以启动专属 Python 交互笔记本内核。")
        : nbState.cells.length === 0
          ? h(
              "div",
              { className: "sciauto-subtle-box space-y-2 p-4 text-center text-xs text-muted-foreground" },
              h("p", null, busyOp === "open" ? "正在加载工程笔记本与内核状态…" : "当前笔记本尚无代码单元。"),
              writable &&
                h(
                  Button,
                  {
                    size: "sm",
                    variant: "secondary",
                    disabled: Boolean(busyOp),
                    onClick: () => callNb("add", { revision: nbState.revision, code: "" }),
                    className: "rounded-full gap-1",
                  },
                  h(PlusSvg, { className: "size-3" }),
                  "新建第一个代码单元",
                ),
            )
          : nbState.cells.map((cell, idx) => {
              const codeVal = drafts[cell.id] ?? cellCode(cell);
              const interrupted = recovery.cell===cell;
              const outs = visibleOutputs(cell);
              return h(
                "div",
                { key: cell.id || idx, "data-nb-cell-id": cell.id, className: "sciauto-nb-cell" },
                h(
                  "div",
                  { className: "sciauto-nb-cell-head" },
                  h("span", { className: "font-mono text-[11px] text-muted-foreground" }, `In [${cell.execution_count ?? " "}]:`),
                  h(
                    "div",
                    { className: "flex items-center gap-1" },
                    h(
                      Button,
                      {
                        size: "sm",
                        variant: "secondary",
                        "data-run-nb-cell": cell.id,
                        disabled: Boolean(busyOp) || !writable || interrupted,
                        onClick: () => !interrupted && runCells([cell]),
                        className: "rounded-full gap-1",
                      },
                      h(PlaySvg, { className: "size-3" }),
                      "运行",
                    ),
                    onInsertPrompt &&
                      h(
                        Button,
                        {
                          size: "sm",
                          variant: "ghost",
                          onClick: () => onInsertPrompt(`请检查以下 Notebook 单元代码与输出：\n\`\`\`python\n${codeVal}\n\`\`\``),
                          className: "rounded-full",
                        },
                        "发送到对话",
                      ),
                    writable &&
                      nbState.cells.length > 1 &&
                      h(
                        Button,
                        {
                          size: "icon-sm",
                          variant: "ghost",
                          "aria-label": "删除代码单元",
                          disabled: Boolean(busyOp),
                          onClick: () => callNb("delete", { revision: nbState.revision, cell: cell.id }),
                        },
                        h(TrashSvg, { className: "size-3" }),
                      ),
                  ),
                ),
                h(InlineSelectionEditBar, {
                  projectId: pid,
                  chatId: session?.id || "",
                  modelId: session?.model || "",
                  filePath: nbState.activeFile ? `${nbState.activeFile}#cell_${idx + 1}.py` : `cell_${idx + 1}.py`,
                  value: codeVal,
                  writable: writable && !busyOp,
                  request,
                  onChangeValue: (nextCode) => updateDraft(cell,nextCode),
                }),
                h("textarea", {
                  ref:interrupted ? recovery.input : undefined,
                  "aria-label": `Notebook 代码单元 ${idx + 1}`,
                  rows: Math.max(2, Math.min(12, codeVal.split("\n").length)),
                  disabled: !writable,
                  value: codeVal,
                  onChange: (e) => updateDraft(cell,e.target.value),
                  onBlur: () => {
                    const orig = cellCode(cell);
                    if (writable && codeVal !== orig) {
                      callNb("edit", { revision: nbState.revision, cell: cell.id, code: codeVal });
                    }
                  },
                  className: "sciauto-nb-textarea",
                }),
                interrupted && recovery.confirm && h("div",{role:"status",className:"sciauto-banner-warn flex flex-wrap items-center justify-between gap-2 rounded-lg p-2 text-xs"},
                  "内核可能已重置。请核对代码和所需变量，避免重复写入文件或提交任务。",
                  h(Button,{size:"sm",type:"button","data-confirm-nb-cell":cell.id,onClick:recovery.confirm},"确认仅运行本单元")),
                h(WidgetGroup, {
                  cell,
                  epoch: nbState.epoch,
                  disabled: Boolean(busyOp) || !writable,
                  change: (cellId, ep, controlId, value) =>
                    callNb("widget", { revision: nbState.revision, id: cellId, epoch: ep, control: controlId, value }),
                }),
                outs.length > 0 &&
                  h(
                    "div",
                    { className: "sciauto-nb-out space-y-1.5" },
                    h("span", { className: "block font-mono text-[11px] text-muted-foreground" }, `Out [${cell.execution_count ?? idx + 1}]:`),
                    outs.map((o, oIdx) => renderCellOutputItem(o, oIdx)),
                  ),
              );
            }),
    ),
  );
}

export function SplitTerminalStudio({ project, request }) {
  return h(
    "section",
    { "data-split-terminal-studio": "true", className: "sciauto-split-studio sciauto-split-terminal-dark" },
    h(
      "div",
      { className: "sciauto-split-toolbar sciauto-split-toolbar-dark" },
      h(
        "div",
        { className: "flex items-center gap-2" },
        h(TerminalSvg, { className: "size-3.5 text-muted-foreground" }),
        h("span", { className: "font-mono text-xs font-medium" }, "终端"),
      ),
      h(
        "span",
        { className: "inline-flex items-center gap-1.5 font-mono text-[11px] opacity-80" },
        h("span", { className: "sciauto-led sciauto-led-ok" }),
        h(CloudHostMiniSvg, { className: "size-3" }),
        project?.title || "交互会话",
      ),
    ),
    h(
      "div",
      { className: "min-h-0 flex-1 overflow-auto p-2" },
      h(HostTerminal, { project, request }),
    ),
  );
}
