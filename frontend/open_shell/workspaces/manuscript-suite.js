// Clean-room MIT Manuscript, Literature Shelf, Dual-Engine Compiler & Figure Gallery Suite for SCIAuto Open Shell.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { BookSvg, ChartSvg, DownloadSvg, PackageZipSvg, SparklesSvg, PlusSvg, EyeSvg, CodeSvg,
  TargetSvg, FlaskMveSvg, AlertTriangleSvg, ShieldCheckSvg, LayersSvg, CloseXSvg, SendPromptSvg } from "./sciauto-icons.js";
import { encodeBytesBase64, makeIntent } from "../api/rpc-client.js";
import { draftScope, useWindowDrafts } from "../store/window-drafts.js";
import { archiveNotice, packageFile } from "../../ui/figure-package.js";
import { downloadArtifact } from "../components/project-downloads.js";
import { ModalDialog } from "../components/modal-dialog.js";
import { EmptyStateGraphic } from "../components/visual-graphics.js";
import { labelIndex } from "../../ui/tex-labels.js";
import { hasPdfHeader } from "../components/pdf-preview.js";
import { compilerFailure, DependencyAction, parseCompileDiagnostics, useCompilerRetry } from "../components/split-workbench.js";
import { InteractiveSvgRedrawStage } from "../workspaces/images-workspace.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

export function StructuredStudyDesignForm({ designJson, writable = true, onChangeJson }) {
  const parsed = React.useMemo(() => {
    try {
      const obj = JSON.parse(designJson || "{}");
      return obj && typeof obj === "object" ? obj : {};
    } catch {
      return {};
    }
  }, [designJson]);

  function patchDesign(patch) {
    const next = {
      failureCondition: "",
      mechanisms: [],
      task: "",
      prediction: "",
      alternative: "",
      minimalExperiment: "",
      neighbours: [],
      observations: [],
      ...parsed,
      ...patch,
    };
    onChangeJson?.(JSON.stringify(next, null, 2));
  }

  const cells = [
    ["task", "研究问题", "核心科学问题与任务边界", "输入研究问题…", TargetSvg, "text-muted-foreground"],
    ["failureCondition", "排除条件", "可证伪失败条件", "何种结果说明假设不成立…", AlertTriangleSvg, "text-muted-foreground"],
    ["prediction", "预期结果", "主假设定量预测", "预期指标变化…", SparklesSvg, "text-muted-foreground"],
    ["minimalExperiment", "预实验", "预实验方案", "样本子集与对照设置…", FlaskMveSvg, "text-muted-foreground"],
    ["alternative", "替代解释", "竞争性替代解释", "潜在干扰因素…", ShieldCheckSvg, "text-muted-foreground"],
  ];

  return h(
    "div",
    { "data-structured-study-form": "true", className: "space-y-2 text-xs" },
    h(
      "div",
      { className: "sciauto-blueprint-grid" },
      cells.map(([field, badge, ariaLbl, ph, CellIcon, toneCls]) =>
        h(
          "label",
          { key: field, className: "sciauto-blueprint-cell" },
          h(
            "span",
            { className: "inline-flex items-center gap-1.5 text-[11px] font-semibold text-foreground" },
            h(CellIcon, { className: `size-3 shrink-0 ${toneCls}` }),
            badge,
          ),
          h("input", {
            "aria-label": ariaLbl,
            disabled: !writable,
            value: parsed[field] || "",
            placeholder: ph,
            onChange: (e) => patchDesign({ [field]: e.target.value }),
            className: "sciauto-blueprint-input",
          }),
        ),
      ),
      h(
        "label",
        { className: "sciauto-blueprint-cell" },
        h(
          "span",
          { className: "inline-flex items-center gap-1.5 text-[11px] font-semibold text-foreground" },
          h(LayersSvg, { className: "size-3 shrink-0 text-muted-foreground" }),
          "机制",
        ),
        h("input", {
          "aria-label": "候选机制标签",
          disabled: !writable,
          value: Array.isArray(parsed.mechanisms) ? parsed.mechanisms.join(", ") : "",
          placeholder: "稀疏正则, 泊松先验…",
          onChange: (e) =>
            patchDesign({
              mechanisms: e.target.value
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean),
            }),
          className: "sciauto-blueprint-input",
        }),
      ),
    ),
    Array.isArray(parsed.neighbours) &&
      parsed.neighbours.length > 0 &&
      h(
        "div",
        { className: "flex flex-wrap gap-1.5" },
        parsed.neighbours.map((nb, i) =>
          h("span", { key: nb.doi || i, className: "sciauto-chip font-mono text-[10px]" }, `近邻: ${nb.title || nb.doi}`),
        ),
      ),
    h(
      "details",
      { className: "sciauto-disclosure" },
      h("summary", null, "JSON 源码"),
      h("textarea", {
        "aria-label": "研究设计原始 JSON",
        rows: 4,
        value: designJson,
        disabled: !writable,
        onChange: (e) => onChangeJson?.(e.target.value),
        className: "mt-1.5 w-full font-mono text-[11px]",
      }),
    ),
  );
}

// These panels are keyed by project and chat. Retired panels must not launch a second RPC.
function usePaperActions({project, session, request, writable=true}) {
  const [banner, notify]=React.useState(null), [busy, setBusy]=React.useState(false);
  const live=React.useRef(true), running=React.useRef(false);
  const pid=project?.id, cid=session?.id;
  React.useLayoutEffect(()=>{
    live.current=true;
    return ()=>{live.current=false;};
  },[]);
  const send=React.useCallback(async(action, args={})=>{
    if(!live.current||!pid||!cid)throw Error("请先选择对话");
    const scope=action==="vector"?{project:pid}:{project:pid,chat:cid};
    const result=await request(action,{...scope,...args});
    if(!live.current)throw Error("已离开工作区");
    return result;
  },[pid,cid,request]);

  async function run(action, readOnly=false) {
    if(running.current||!live.current||(!writable&&!readOnly))return;
    running.current=true;
    setBusy(true);
    notify(null);
    try {
      const text=await action();
      if(live.current&&text)notify({text});
    } catch(error) {
      if(live.current)notify({error:true,text:error.message||"操作未完成，请重试"});
    } finally {
      running.current=false;
      if(live.current)setBusy(false);
    }
  }
  return {busy, banner, notify, run, send, writable, live, running, ready:Boolean(pid&&cid&&request)};
}

function paperBanner(banner, action) {
  if(!banner)return null;
  return h("div",{role:banner.error?"alert":"status",
    className:"flex flex-wrap items-center justify-between gap-2 rounded-lg px-3 py-1.5 text-xs "+(banner.error?"sciauto-banner-error":"sciauto-banner-ok")},
    h("span",{className:"min-w-0 break-words"},banner.text), action);
}

function drawerButton(open,toggle,label,close,title) {
  return h("button",{type:"button","aria-label":open?close:label,title:open?"收起":title,
    "aria-expanded":open,onClick:()=>toggle(v=>!v),
    className:"sciauto-icon-action"+(open?" sciauto-icon-action-active":"")},
    h(open?CloseXSvg:PlusSvg,{className:"size-3.5"}));
}

function useRetryIntent() {
  const last=React.useRef(null);
  return {
    get(key) {
      if(last.current?.key!==key)last.current={key,intent:makeIntent()};
      return last.current.intent;
    },
    clear(){last.current=null;}
  };
}

function worksOf(result) {
  if(!Array.isArray(result?.works))throw Error("书架未返回文献清单");
  return result.works;
}

function importReceipt(result,intent,count) {
  const events=(result.events||[]).filter(e=>e.intent?.replaceAll("-","")===intent);
  const ids=new Set(result.works.map(w=>w.id));
  const failed=events.find(e=>!e.id||!ids.has(e.id));
  if(failed)throw Error(failed.detail||failed.status||"部分文献未能导入，请核对标识");
  if(events.length!==count)throw Error("未收到全部文献的导入回执，请重试");
  return "已导入 "+count+" 条记录，书架共 "+ids.size+" 篇";
}

async function verifiedPaper(work,file) {
  if(file?.id!==work.id||!file.pdf||!Number.isSafeInteger(file.pages)||file.pages<1)
    throw Error("全文文件与所选文献不符或内容缺失");
  const bytes=Uint8Array.fromBase64?Uint8Array.fromBase64(file.pdf):Uint8Array.from(atob(file.pdf),ch=>ch.charCodeAt(0));
  const hash=await crypto.subtle.digest("SHA-256",bytes);
  const sha=Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("");
  if(sha!==file.sha||(work.file?.sha&&work.file.sha!==sha))throw Error("全文摘要不符，请刷新后核查版本");
  return bytes;
}

function useShelf({send,run,live,ready},downloads) {
  const [works,setWorks]=React.useState([]), [problem,setProblem]=React.useState("");
  const serial=React.useRef(0), retry=useRetryIntent();
  const refresh=React.useCallback(async()=>{
    if(!ready)return;
    const token=++serial.current;
    try {
      const rows=worksOf(await send("paper-state"));
      if(token===serial.current){ setWorks(rows); setProblem(""); }
    } catch(error) {
      if(live.current&&token===serial.current)setProblem(error.message);
    }
  },[ready,send]);
  React.useEffect(()=>{void refresh();},[refresh]);

  function load(text,reset) {
    if(!text)return;
    return run(async()=>{
      const intent=retry.get(text);
      const result=await send("paper-import",{text,intent});
      const rows=worksOf(result);
      serial.current++;
      setWorks(rows);
      setProblem("");
      const count=text.split(/\r?\n/).filter(s=>s.trim()).length;
      if(result.events?.some(e=>e.intent?.replaceAll("-","")===intent&&e.status==="失败"))retry.clear();
      const message=importReceipt(result,intent,count);
      retry.clear();
      reset("");
      return message;
    });
  }
  function download(work) {
    return run(async()=>{
      const file=await send("paper-open",{key:work.id});
      await verifiedPaper(work,file);
      if(!live.current)return;
      const name=work.id.replace(/[^a-zA-Z0-9._-]/g,"_")+".pdf";
      if(!downloadArtifact(downloads,name,file.pdf,"application/pdf"))throw Error("无法启动 PDF 下载");
      await refresh();
      return "已核验全文版本 "+(work.title||work.id)+"（"+file.pages+" 页 · SHA "+file.sha.slice(0,10)+"）";
    },Boolean(work.file));
  }
  return {works,problem,refresh,load,download};
}

function shelfWork(work,{download,busy,writable,onInsertPrompt}) {
  const title=work.title||work.id, action=work.file?"下载已核 PDF":"获取开放全文";
  return h("li",{key:work.id,className:"sciauto-topo-tile"},
    h("div",{className:"min-w-0 flex-1 space-y-0.5"},
      h("strong",{className:"block truncate text-foreground"},title),
      h("span",{className:"block font-mono text-[10px] text-muted-foreground"},
        work.id+(work.file?.sha?" · "+work.file.sha.slice(0,8):""))),
    h("div",{className:"sciauto-icon-strip"},
      h("button",{type:"button","aria-label":action,title:action,disabled:busy||(!work.file&&!writable),
        onClick:()=>download(work),className:"sciauto-icon-action"},h(DownloadSvg,{className:"size-3.5"})),
      onInsertPrompt&&h("button",{type:"button","aria-label":"引用文献 "+title,title:"引用至对话",
        onClick:()=>onInsertPrompt("请核对书架文献《"+title+"》("+work.id+") 的实验前提与核心指标："),
        className:"sciauto-icon-action"},h(SendPromptSvg,{className:"size-3.5"}))));
}

function ShelfList({actions,onInsertPrompt,active,downloads}) {
  const {busy,writable}=actions;
  const {works,load,download,problem,refresh}=useShelf(actions,downloads);
  const [open,toggle]=React.useState(false), [text,setText]=React.useState("");
  if(!active)return null;
  return h("section",{className:"sciauto-rail-card space-y-2.5"},
    h("div",{className:"flex items-center justify-between"},
      h("div",{className:"flex items-center gap-2"},
        h("span",{className:"sciauto-icon-badge"},h(BookSvg,{className:"size-3.5"})),
        h("strong",{className:"text-foreground"},"文献书架 ("+works.length+")")),
      writable&&drawerButton(open,toggle,"按 DOI 或 arXiv 批量导入文献","收起批量导入","批量导入 DOI / arXiv / PMID")),
    open&&writable&&h("form",{onSubmit:e=>{e.preventDefault();load(text.trim(),setText);},className:"sciauto-drawer-card space-y-2"},
      h("textarea",{"aria-label":"文献标识或论文 URL",rows:3,disabled:busy,value:text,
        onChange:e=>setText(e.target.value),placeholder:"每行一个 DOI / arXiv / PMID / URL…",className:"w-full font-mono text-xs"}),
      h("div",{className:"flex justify-end"},h(Button,{type:"submit",size:"sm",variant:"default",
        disabled:busy||!text.trim(),className:"rounded-full"},"导入"))),
    problem&&h("div",{role:"alert"},problem,h(Button,{onClick:refresh,disabled:busy,size:"sm"},"重新加载")),
    works.length?h("ul",{className:"max-h-64 space-y-1.5 overflow-y-auto pt-1"},
      works.map(w=>shelfWork(w,{download,busy,writable,onInsertPrompt}))):
      !problem&&h(EmptyStateGraphic,{kind:"papers",title:"暂无文献"}));
}

function useReadingNotes({send,run}) {
  const [rows,setRows]=React.useState([]), [problem,setProblem]=React.useState("");
  const retry=useRetryIntent();
  React.useEffect(()=>{
    let current=true;
    send("reading-history").then(({memos=[]})=>{
      if(!Array.isArray(memos))throw Error("阅读笔记清单不完整");
      if(current)setRows(saved=>[...saved,...memos.filter(m=>!saved.some(s=>s.id===m.id))]);
    }).catch(e=>{if(current)setProblem(e.message);});
    return ()=>{current=false;};
  },[send]);
  function save(identifier,value,reset) {
    if(!value||!identifier)return;
    return run(async()=>{
      const intent=retry.get(JSON.stringify([identifier,value]));
      const row=await send("reading-memo",{identifier,value,intent});
      if(row?.id!==intent||row.value!==value||!row.identity)throw Error("尚未确认保存内容，请重试");
      retry.clear();
      setRows(previous=>[row,...previous.filter(m=>m.id!==row.id)]);
      reset("");
      return "已保存个人阅读笔记";
    });
  }
  return {rows,problem,save};
}

function ReadingNotes({actions,active}) {
  const {rows,problem,save}=useReadingNotes(actions);
  const {busy,writable}=actions;
  const [open,toggle]=React.useState(false),[query,setQuery]=React.useState(""),[note,setNote]=React.useState("");
  if(!active)return null;
  return h("section",{className:"sciauto-rail-card space-y-2.5"},
    h("div",{className:"flex items-center justify-between"},
      h("strong",{className:"text-foreground"},"阅读笔记 ("+rows.length+")"),
      writable&&drawerButton(open,toggle,"新增精读锚点笔记","收起精读笔记表单","记录个人阅读笔记")),
    open&&writable&&h("form",{onSubmit:e=>{e.preventDefault();save(query.trim(),note.trim(),setNote);},
      className:"sciauto-drawer-card space-y-2"},
      h("input",{"aria-label":"文献 DOI 或标识",value:query,disabled:busy,onChange:e=>setQuery(e.target.value),
        placeholder:"DOI / arXiv / PMID / URL",className:"w-full font-mono text-xs"}),
      h("input",{"aria-label":"方法学摘录或批判笔记",value:note,disabled:busy,onChange:e=>setNote(e.target.value),
        placeholder:"记录实验控制变量、样本量或局限…",className:"w-full text-xs"}),
      h("div",{className:"flex justify-end"},h(Button,{type:"submit",size:"sm",variant:"default",
        disabled:busy||!query.trim()||!note.trim(),className:"rounded-full"},"保存"))),
    problem&&h("p",{role:"alert"},problem),
    rows.length?h("ul",{className:"max-h-60 space-y-1.5 overflow-y-auto"},
      rows.map(r=>h("li",{key:r.id,className:"rounded-lg border bg-background/70 px-2.5 py-1.5 text-[11px]"},
        r.identity+" · "+r.value))):!problem&&h(EmptyStateGraphic,{kind:"memory",title:"暂无笔记"}));
}

function noChat() {
  return h("div",{className:"sciauto-rail-card text-xs text-muted-foreground"},"请先选择对话。");
}

export function LiteratureShelfAndReadingPanel({active=true,...props}) {
  const actions=usePaperActions(props);
  if(!actions.ready)return active?noChat():null;
  return h("div",active?{"data-literature-shelf-panel":"true",className:"space-y-3 text-xs"}:{hidden:true},
    active&&paperBanner(actions.banner),
    h("div",{className:"sciauto-bento-2 items-start"},
      h(ShelfList,{active,actions,downloads:props.downloads,onInsertPrompt:props.onInsertPrompt}),h(ReadingNotes,{active,actions})));
}

async function citationKeys(request, scope, source) {
  if (!source.trim()) return [];
  const rows = await request("bib-keys", {...scope, files:{"references.bib":source}});
  if (!Array.isArray(rows)||rows.some(row=>typeof row?.key!=="string"||!row.key.trim())) throw Error("参考文献索引无效");
  return rows.map(row => row.key);
}

export function draftPayload(state, source) {
  return state.workspace ? {source, workspace:state.workspace} : source;
}

function validateSource(state) {
  if (!Number.isSafeInteger(state?.rev) || state.rev < 0 || typeof state.source !== "string")
    throw Error("文稿或参考文献版本不完整，请重新加载");
}

export async function loadSources(request, scope, onFailure) {
  // A failed network read must not mask a permission denial from the other engine.
  const reads=await Promise.allSettled(["typ","tex"].map(async kind=>request("research-desk",{...scope,kind})));
  const [typ,tex]=reads.map(read=>read.value);
  const bib = tex?.bibtex;
  const errors=reads.filter(read=>read.status==="rejected").map(read=>read.reason);
  try {
    if(errors.length)throw errors[0];
    [typ,tex,bib].forEach(validateSource);
    return {typ,tex,bib:{...bib, keys:await citationKeys(request,scope,bib.source)}};
  } catch(error) {
    onFailure?.({typ,tex,bib},errors.length?errors:[error]);
    throw error;
  }
}

function versionReceipt(state,saved) {
  const rev=saved?.rev;
  if(!Number.isSafeInteger(rev)||(rev!==state.rev&&rev!==state.rev+1))
    throw Error("服务未确认当前版本，请核对后重试");
  if(!sameFile(state.workspace,saved.workspace)||
    ["sha","stamp"].some(field=>state.workspace?.[field]&&!saved.workspace?.[field]))
    throw Error("工作区文件身份已改变，请核对后重试");
  return {...state,rev,workspace:saved.workspace??state.workspace,workspaceDirty:false};
}

function withMember(state,kind,name,value) {
  const pkg=state.package??{folder:"",entry:"main."+kind,files:{}};
  return {...state,packageDirty:true,package:{...pkg,files:{...pkg.files,[name]:value}}};
}

function currentChart(image,record) {
  if(record?.id!==image.id||record.head!==image.version||record.version!==image.version||record.svg!==image.svg)
    throw Error("图件版本或内容不一致，请重新核对");
  const source=record.sourceData;
  if(source?.status!=="current"||(source.upstream&&source.upstream.status!=="current"))
    throw Error("图件数据或上游工作流已变化或尚未核实，请先在图库核对");
  return encodeBytesBase64(new TextEncoder().encode(record.svg));
}

function validChart(row) {
  return [row?.id,row?.version].every(key=>typeof key==="string"&&/^[a-f0-9]{32}$/.test(key));
}

async function chartBytes(send,{id,version},project,chat) {
  const image=await send("vector",{image:id});
  if(image?.scienceChat!==chat||image.codeProject!==project||image.id!==id||image.version!==version||
      typeof image.svg!=="string"||!image.svg.trim())
    throw Error("图件与当前会话或版本不符，请重新读取文稿");
  return currentChart(image,await send("science-attachment",{image:id,version}));
}

function appendChart(draft,{id,version},bytes) {
  const files=draft.package?.files??{};
  const taken=new Map(Object.keys(files).map(key=>[key.split("/")[0].toLowerCase(),key]));
  const stem="figure-"+id+"-"+version;
  let name=stem+".svg",index=1;
  while(taken.has(name)) {
    if(files[name]===bytes)break;
    name=stem+"-"+(++index)+".svg";
  }
  // Deduplicate only the exact fragment we append, not examples elsewhere in the manuscript.
  const fragment='\n\n#image("'+name+'")\n';
  if(draft.source.endsWith(fragment)&&files[name]===bytes)return draft;
  const next=files[name]===bytes?draft:withMember(draft,"typ",name,bytes);
  return {...next,source:draft.source+fragment};
}

async function saveManuscript(send,kind,state,library) {
  const next=library===undefined?state:withMember(state,kind,"references.bib",library);
  const content=!next.packageDirty?draftPayload(state,state.source):
    {source:state.source,package:next.package,...(state.workspace?{workspace:state.workspace}:{})};
  const saved=await send("save-draft",{kind,base:state.rev,content});
  const updated=versionReceipt(next,saved);
  const restored=state.workspaceDirty&&saved.workspace;
  if(!updated.rev||(updated.rev===state.rev&&(next.packageDirty||(!restored&&state.source!==state.savedSource))))
    throw Error("未确认新草稿版本，请重新核对");
  return {...updated,packageDirty:false,savedSource:state.source};
}

function compileMessage({error,log}) {
  const detail=typeof error==="string" ? error : error?.message;
  return detail||log||"编译未生成有效 PDF，请核查编译器日志";
}

function compileFailure(result) {
  const text=compileMessage(result);
  const parsed=parseCompileDiagnostics(result.log||text);
  const line=Number(result.error?.line)>0 ? Number(result.error.line) : parsed.lines[0]?.line;
  return line?"编译失败（第 "+line+" 行）"+(parsed.headlines[0]||text):text;
}

function sameFile(left,right) {
  return Boolean(left)===Boolean(right)&&left?.path===right?.path&&left?.filekey===right?.filekey;
}

function modified(item) {
  return item.packageDirty||item.source!==item.savedSource;
}

// Never retain the whole research desk (PDF, logs, papers, datasets) with a draft.
function pendingSource({rev,source,savedSource,workspace,packageDirty,package:bundle}) {
  return {rev,source,savedSource,workspace,...(packageDirty?{packageDirty,package:bundle}:{})};
}

function samePackage(left,right) {
  if(!left?.files||!right?.files)return false;
  if(left.folder!==right.folder||left.entry!==right.entry)return false;
  const names=Object.keys(left.files);
  return names.length===Object.keys(right.files).length&&names.every(name=>left.files[name]===right.files[name]);
}

// A previous save may have completed while this editor was unmounted.
function containsPendingChanges(fresh,pending) {
  return fresh.rev>=pending.rev&&fresh.source===pending.source&&
    (!pending.packageDirty||samePackage(pending.package,fresh.package));
}

function unchangedBase(fresh,pending) {
  return pending.rev===fresh.rev&&pending.savedSource===fresh.source&&
    pending.workspace?.sha===fresh.workspace?.sha;
}

function restoreSource(fresh,pending) {
  const state={...fresh,savedSource:fresh.source};
  if(!pending)return state;
  const same=sameFile(pending.workspace,fresh.workspace);
  if(same&&containsPendingChanges(fresh,pending))return state;
  const conflict=!same||!unchangedBase(fresh,pending);
  return {...fresh,...pending,workspace:conflict?pending.workspace:fresh.workspace,conflict};
}

const sourceNames={typ:"Typst",tex:"LaTeX",bib:"BibTeX"};

function accessDenied(error) {
  return [401,403,404,410].includes(error?.status)||
    ["window_session_expired","permission_denied","forbidden","unauthorized"].includes(error?.code);
}

function recoveryCopies(pending,observed,errors) {
  if(errors.some(accessDenied))return [];
  return Object.keys(sourceNames).filter(kind=>pending[kind]&&
    (!observed[kind]||sameFile(pending[kind].workspace,observed[kind].workspace)))
    .map(kind=>({name:sourceNames[kind],source:pending[kind].source}));
}

function useManuscript({send,run,notify,ready,running,live,writable},{project,session,environmentView,manuscriptDrafts,scope}) {
  const [view,render]=React.useState({engine:"typ",sources:null});
  const [copies,setCopies]=React.useState([]);
  // An input and the next click can both arrive before the scheduled render.
  const current=React.useRef(view);
  const [output,setOutput]=React.useState(null);
  const display=(sources,engine)=>{
    current.current={sources,engine};
    render(current.current);
    if(!writable)return;
    const pending={};
    for(const [name,item] of Object.entries(sources)) {
      if(modified(item))pending[name]=pendingSource(item);
    }
    manuscriptDrafts.set(scope,Object.keys(pending).length?{engine,...pending}:null);
  };
  const reload=()=>run(async()=>{
    setOutput(null);
    // Only an explicit, confirmed reload of an open editor discards pending text.
    const pending=writable&&!view.sources?manuscriptDrafts.get(scope):null;
    const data=await loadSources(send,{},(observed,errors)=>{
      if(live.current&&pending)setCopies(recoveryCopies(pending,observed,errors));
    });
    if(!live.current)return;
    if(copies.length)setCopies([]);
    const values={};
    for(const kind of ["typ","tex","bib"])values[kind]=restoreSource(data[kind],pending?.[kind]);
    display(values,pending?.engine??view.engine);
    if(view.sources)return "已读取最新文稿与参考文献";
  },true);
  React.useEffect(()=>{if(ready&&!view.sources)void reload();},[ready]);

  const hasPending=()=>writable&&Boolean(manuscriptDrafts.get(scope));
  function update(key,value) {
    if(!live.current||!writable)return;
    const {sources,engine}=current.current;
    display({...sources,[key]:value},engine);
  }
  function edit(key,source) {
    const {sources}=current.current;
    if(!live.current||running.current||(key!=="engine"&&(!writable||sources[key].conflict)))return;
    setOutput(null);
    notify(null);
    if(key==="engine")display(sources,source);
    else update(key,{...sources[key],source});
  }
  const insertChart=chart=>run(async()=>{
    const {sources,engine}=current.current, draft=sources[engine];
    if(engine!=="typ"||draft.workspace||draft.conflict)return;
    const bytes=await chartBytes(send,chart,project.id,session.id);
    const next=appendChart(draft,chart,bytes);
    if(next===draft)return "文末已有相同的图件语句，未重复追加";
    setOutput(null);
    update(engine,next);
    return "已在文末插入数据图，保存草稿后将保留此版本";
  });
  const saveBib=event=>{
    event.preventDefault();
    const {bib}=current.current.sources;
    if(bib.conflict)return;
    return run(async()=>{
      setOutput(null);
      const keys=await citationKeys(send,{},bib.source);
      const saved=await send("bib-save",{base:bib.rev,source:draftPayload(bib,bib.source)});
      const next=versionReceipt(bib,saved);
      if(saved.source!==bib.source||(saved.rev===bib.rev&&modified(bib)&&!(bib.workspaceDirty&&saved.workspace)))
        throw Error("服务未确认参考文献内容或版本，请核对后重试");
      update("bib",{...next,keys,savedSource:bib.source});
      return "已保存工程参考文献，共 "+keys.length+" 个引文键";
    });
  };
  const submit=action=>run(async()=>{
    const {sources,engine}=current.current, draft=sources[engine], bib=sources.bib;
    if(draft.conflict)return;
    setOutput(null);
    if(action!=="save"&&modified(bib))throw Error("请先保存已编辑的参考文献，再继续操作");
    const next=await saveManuscript(send,engine,draft,action==="attach"?bib.source:undefined);
    update(engine,next);
    if(action!=="compile")return "已保存草稿 v"+next.rev;
    const result=await send("compile-draft",{kind:engine,rev:next.rev});
    if(result?.rev!==next.rev)throw Error("编译结果与所选版本不符");
    if(result.ok!==true||!hasPdfHeader(result.pdf)) {
      setOutput({log:result.log,error:result.error,failure:compilerFailure(result.error,engine,project.id,environmentView)});
      throw Error(compileFailure(result));
    }
    setOutput(result);
    return "已编译草稿 v"+next.rev+"，可在下方预览 PDF";
  });
  const {engine,sources}=view, bib=sources?.bib;
  return {engine,draft:sources?.[engine],bib,dirty:bib&&modified(bib),hasPending,sources,copies,output,saveBib,submit,edit,reload,insertChart};
}

function Bibliography({editor,disabled}) {
  const {bib,draft,dirty,edit,saveBib,submit}=editor;
  const attached=draft.package?.files?.["references.bib"];
  const changed=bib.source!==attached&&Boolean(bib.source.trim());
  return h("form",{onSubmit:saveBib,className:"sciauto-rail-card space-y-2.5"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("strong",{className:"text-foreground"},"工程参考文献 "+(dirty?"（未保存）":"("+bib.keys.length+")")),
      h(Button,{type:"submit",size:"sm",variant:"secondary",disabled:disabled||!!bib.conflict,className:"rounded-full"},"保存 BibTeX")),
    !dirty&&bib.keys.length>0&&h("div",{className:"flex flex-wrap gap-1"},
      bib.keys.slice(0,16).map(k=>h("code",{key:k,className:"sciauto-chip font-mono text-[10px]"},"@"+k))),
    h("textarea",{"aria-label":"编辑工程 BibTeX 源码",rows:6,disabled,readOnly:!!bib.conflict,value:bib.source,
      onChange:e=>edit("bib",e.target.value),placeholder:"@article{key, ...}",className:"w-full font-mono text-xs"}),
    !dirty&&!bib.source.trim()&&attached?.trim()&&h("p",{className:"text-muted-foreground"},
      "工程参考库为空，编译仍使用稿件中保存的 references.bib。"),
    changed&&h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("span",{className:"text-muted-foreground"},attached===undefined?
        "工程参考库加入稿件后才会随稿编译。":"编译将使用稿件内原有的 references.bib。"),
      h(Button,{type:"button",size:"sm",variant:"outline",disabled:disabled||dirty||!!draft.conflict,onClick:()=>submit("attach")},
        attached===undefined?"加入稿件并保存":"替换稿件中的 references.bib 并保存")));
}

function DraftLabels({draft}) {
  const issues=React.useMemo(()=>labelIndex(draft.package?.entry||"main.tex",draft.source,draft.package?.files||{}).issues,[draft]);
  if(!issues.length)return null;
  return h("div",{className:"flex flex-wrap items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px] sciauto-banner-warn"},
    h("strong",null,"引用标签诊断 ("+issues.length+")"),
    issues.map(iss=>h("span",{key:iss.type+":"+iss.key,className:"sciauto-chip font-mono"},
      (iss.type==="missing"?"缺失引用 ":"重复标签 ")+iss.key+" (第 "+iss.locations[0].line+" 行)")));
}

function DraftReload({editor,busy}) {
  const [confirm,show]=React.useState(false);
  const close=React.useCallback(()=>show(false),[]);
  return h(React.Fragment,null,
    h(Button,{size:"sm",variant:"ghost",disabled:busy,title:"重新读取两种文稿和参考文献",
      onClick:()=>editor.hasPending()?show(true):editor.reload()},"读取最新"),
    h(ModalDialog,{open:confirm,title:"放弃未保存的修改？",onClose:close,maxWidth:"26rem"},
      h("p",null,"读取成功后，最新版本将替换本页的 Typst、LaTeX 和 BibTeX 内容。"),
      h("div",{className:"flex justify-end gap-2"},
        h(Button,{size:"sm",variant:"outline",onClick:close},"取消"),
        h(Button,{size:"sm",variant:"destructive",disabled:busy,onClick:()=>{close();editor.reload();}},"放弃修改并读取"))));
}

function DraftToolbar({editor,busy,disabled,run,retry,downloads}) {
  const {engine,output,edit,submit}=editor;
  const button={size:"sm",disabled,className:"rounded-full"};
  return h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
    h("div",{className:"flex items-center gap-2"},
      h("span",{className:"sciauto-icon-badge"},h(CodeSvg,{className:"size-3.5"})),h("strong",null,"文稿编译")),
    h("div",{className:"flex flex-wrap items-center gap-1.5"},
      h("div",{className:"sciauto-segmented"},
        [["typ","Typst (.typ)"],["tex","LaTeX (.tex)"]].map(([kind,label])=>h("button",{
          key:kind,type:"button","data-active":String(engine===kind),"aria-pressed":engine===kind,
          disabled:busy,onClick:()=>{if(engine!==kind)edit("engine",kind);},className:"sciauto-segmented-btn"},label))),
      h(DraftReload,{editor,busy}),
      h(Button,{...button,variant:"outline",onClick:()=>submit("save")},"保存草稿"),
      !retry&&h(Button,{...button,onClick:()=>submit("compile")},"编译 PDF"),
      output?.pdf&&h(Button,{...button,variant:"secondary",onClick:()=>run(()=>{
        if(!downloadArtifact(downloads,"manuscript-"+engine+".pdf",output.pdf,"application/pdf"))throw Error("当前环境无法下载 PDF");
        return downloads ? "" : "已发起 PDF 下载";
      },true)},h(DownloadSvg,{className:"size-3"}),"下载编译 PDF")));
}

export function BibtexAndDraftCompilerPanel(props) {
  const manuscriptDrafts=useWindowDrafts(props.manuscriptDrafts,undefined,props.request);
  if(props.session?.project&&props.session.project!==props.project?.id)return props.active===false?null:noChat();
  const scope=draftScope(props.project,props.session,"compiler",props.project?.role);
  const writable=props.writable!==false&&props.project?.role!=="reader";
  return h(CompilerEditor,{...props,key:JSON.stringify([manuscriptDrafts.id,scope,writable]),manuscriptDrafts,scope,writable});
}

function DraftNotice({editor}) {
  if(!editor.hasPending())return null;
  const changed=Object.keys(sourceNames).filter(kind=>modified(editor.sources[kind]));
  const conflicts=changed.filter(kind=>editor.sources[kind].conflict);
  return h("p",{className:conflicts.length?"sciauto-banner-warn rounded-lg px-3 py-1.5":"text-muted-foreground",
    role:conflicts.length?"alert":"status"},
    changed.map(kind=>sourceNames[kind]).join("、")+" 未保存，仅保留在本窗口。",
    conflicts.length>0&&(" "+conflicts.map(kind=>sourceNames[kind]).join("、")+" 版本或文件冲突，已禁止覆盖。请复制修改后再读取最新版本。"));
}

function DraftCopies({copies}) {
  if(!copies.length)return null;
  return h("section",{className:"mt-2 space-y-2"},
    h("p",{className:"text-muted-foreground"},"未保存的修改仅保留在本窗口，版本尚未核验。可复制以下内容，重新加载后再编辑。"),
    copies.map(({name,source})=>h("label",{key:name,className:"block space-y-1"},
      h("span",null,name+" 只读副本"),
      h("textarea",{"aria-label":"未保存的 "+name+" 只读副本",rows:5,readOnly:true,value:source,
        className:"w-full font-mono text-xs leading-relaxed"}))));
}

function CompilerEditor({active=true,...props}) {
  const actions=usePaperActions(props), editor=useManuscript(actions,props);
  const disabled=actions.busy||!actions.writable;
  const retry=useCompilerRetry(editor.output?.failure,props.environmentView,
    active && actions.ready && !disabled && (()=>editor.submit("compile")));
  if(!active)return null;
  if(!actions.ready)return noChat();
  if(!editor.draft)return h(DraftReadState,{editor,actions});
  return h(CompilerControls,{editor,actions,retry,disabled,downloads:props.downloads,onManageEnvironment:props.onManageEnvironment});
}

function DraftReadState({editor,actions:{banner,writable}}) {
  return h("div",{className:"sciauto-rail-card text-xs"},
    h("p",{role:banner?"alert":"status"},banner?.text||"正在读取文稿与参考文献…"),
    banner&&h(Button,{size:"sm",variant:"outline",onClick:editor.reload},"重新加载"),
    banner&&writable&&h(DraftCopies,{copies:editor.copies}));
}

function CompilerControls({editor,actions,retry,disabled,downloads,onManageEnvironment}) {
  const {busy,banner,run}=actions;
  return h("div",{"data-manuscript-compiler-panel":"true",className:"space-y-3 text-xs"},
    retry || paperBanner(banner,banner?.error && h(DependencyAction,{issue:editor.output?.error,onManageEnvironment})),
    h("section",{className:"sciauto-rail-card space-y-2.5","aria-busy":busy},
      h(DraftToolbar,{editor,busy,disabled:disabled||!!editor.draft.conflict,run,retry,downloads}),
      h(DraftNotice,{editor}),
      actions.writable&&h(DraftCharts,{editor,busy}),
      h(DraftSource,{editor,disabled,retry})),
    h(Bibliography,{editor,disabled}));
}

function DraftCharts({editor:{draft,engine,insertChart},busy}) {
  if(draft.conflict||engine!=="typ"||draft.workspace)return null;
  const rows=Array.isArray(draft.dataFigures)?draft.dataFigures.filter(validChart):[];
  if(!rows.length)return null;
  return h("details",{className:"sciauto-disclosure"},
    h("summary",null,"插入本会话数据图"+(rows.length===100?"（最近 100 张）":"")),
    h("p",{className:"text-muted-foreground"},"点击后会完整核对图件来源。大文件可能需要更长时间。"),
    h("ul",{className:"max-h-48 space-y-1.5 overflow-y-auto pt-1"},rows.map(row=>
      h("li",{key:row.id,className:"sciauto-topo-tile"},
        h("span",{className:"min-w-0 flex-1 break-words"},row.prompt+" · "+row.version.slice(0,8)),
        h(Button,{type:"button",size:"sm",variant:"outline",disabled:busy,"data-append-chart":row.id,
          onClick:()=>insertChart(row)},"追加到文末")))));
}

function DraftSource({editor:{draft,engine,edit,output},disabled,retry}) {
  return h(React.Fragment,null,
    engine==="tex"&&h(DraftLabels,{draft}),
    h("textarea",{"aria-label":"学术文稿排版源码",rows:12,disabled,readOnly:!!draft.conflict,value:draft.source,
      onChange:e=>edit(engine,e.target.value),className:"w-full font-mono text-xs leading-relaxed",
      placeholder:engine==="typ"?"= Introduction\n在此编写 Typst 正文…":"\\section{Introduction}\n在此编写 LaTeX 正文…"}),
    output?.pdf&&h("object",{"data-inline-pdf-viewer":"true",type:"application/pdf",data:"data:application/pdf;base64,"+output.pdf,
      "aria-label":"学术手稿在线 PDF 预览",className:"sciauto-inline-pdf-frame"}),
    output?.log&&h("details",{open:!output.pdf&&!retry,className:"sciauto-disclosure"},
      h("summary",null,"查看编译器完整输出日志"),h("pre",{className:"sciauto-code-block max-h-40 whitespace-pre-wrap"},output.log)));
}

export function FigureArchiveGallery(props) {
  const pid = props.project?.id || "", cid = props.session?.id || "";
  return h(FigureGallery, {...props, pid, cid, key: JSON.stringify([pid, cid])});
}

function galleryId(row) {
  return row && (row.id || row.intent || row.name);
}

function galleryItems(vectors, figures) {
  const seen = new Set(), counts = {svg:0, png:0}, out = [];
  function add(row, isVector) {
    const id = galleryId(row);
    const kind = isVector ? "svg" : "png", key = kind + ":" + id;
    if (!id || seen.has(key)) return;
    seen.add(key);
    // A revision replacement unmounts its old preview, lightbox and downloads together.
    const identity = JSON.stringify([key, row.version, row.sha256, row.sha, row.state]);
    out.push({...row, id, isVector, identity, eager: counts[kind]++ < 12});
  }
  for (const row of vectors) add(row, true);
  for (const row of figures) add(row, Boolean(row?.svg));
  return out;
}

function useGalleryVectors({pid, request, figures}, revision, notify) {
  const [vectors, setVectors] = React.useState([]);
  React.useEffect(() => {
    if (!pid || !request) return;
    const controller = new AbortController();
    const {signal} = controller;
    request("vectors", {project:pid}, signal).then(res => {
      if (signal.aborted) return;
      const rows = res?.items ?? res;
      if (!Array.isArray(rows)) throw Error("图件列表无效");
      setVectors(rows);
    }).catch(err => {
      if (!signal.aborted) notify({tone:"error", text:err.message || "无法读取图件列表"});
    });
    return () => controller.abort();
  }, [pid, request, figures, revision]);
  return vectors;
}

function verifyGalleryAsset(data, expected) {
  if (!data || data.ok === false) throw Error(data?.error || "图件读取失败");
  for (const [field, value] of Object.entries(expected)) {
    if (value && data[field] != null && data[field] !== value) throw Error("图件标识或版本不符，请刷新图库。");
  }
}

function gallerySvg(data, fallback) {
  if (!data.svg) throw Error("矢量图件内容为空");
  return {owner:data.codeChat || data.scienceChat, svg:data.svg, version:data.version || fallback, src:"data:image/svg+xml;charset=utf-8," + encodeURIComponent(data.svg)};
}

async function readGalleryAsset({pid, request}, item, signal) {
  const {id, version, isVector, sha256} = item;
  const detail = isVector
    ? await request("vector", {project:pid,image:id}, signal)
    : await request("image-data", {project:pid,intent:id}, signal);
  verifyGalleryAsset(detail, {project:pid, image:id, id, version, sha256});
  if (isVector) return gallerySvg(detail, version);
  const b64 = detail.png || detail.data || detail.base64;
  if (!b64) throw Error("位图数据为空");
  const mime = detail.mime || "image/png";
  return {b64, mime, src:`data:${mime};base64,${b64}`};
}

function useGalleryPreview(ctx, item) {
  const [thumb, setThumb] = React.useState(null);
  const inflight = React.useRef(null);
  const lifecycle = React.useRef(null);
  React.useLayoutEffect(() => {
    const controller = new AbortController();
    lifecycle.current = controller.signal;
    return () => controller.abort();
  }, []);
  function read() {
    if (thumb) return Promise.resolve(thumb);
    const signal = lifecycle.current;
    inflight.current ??= readGalleryAsset(ctx, item, signal).then(data => {
      if (!signal.aborted) setThumb(data);
      return data;
    }).finally(() => {inflight.current = null;});
    return inflight.current;
  }
  React.useEffect(() => {
    if (item.eager && (!item.state || item.state === "ready")) read().catch(() => {});
  }, [item.eager]);
  return {thumb, setThumb, read, lifecycle};
}

async function galleryFile(ctx, item, asset, signal) {
  const data = asset.thumb || await asset.read();
  signal.throwIfAborted();
  if (item.isVector && data.owner) {
    const scope = {project:ctx.pid,chat:data.owner,image:item.id,version:data.version};
    const file = await packageFile(scope, (op,args)=>ctx.request(op,args,signal));
    return [file.name,file.data,"application/zip"];
  }
  if (data.svg) return [item.id+".svg", new Blob([data.svg], {type:"image/svg+xml"}), "image/svg+xml"];
  return [item.id+".png", data.b64, data.mime];
}

function useGalleryCard(ctx, item) {
  const asset = useGalleryPreview(ctx,item);
  const exporting = React.useRef(false);
  const [lightbox, setLightbox] = React.useState(false);
  async function run(action) {
    const signal = asset.lifecycle.current;
    try { await action(signal); }
    catch (err) {
      if (!signal.aborted) ctx.notify({tone:"error",text:err.message || "图件操作失败"});
    }
  }
  const preview = () => run(async signal => {
    await asset.read();
    if (!signal.aborted) setLightbox(true);
  });
  const download = () => run(async signal => {
    if (exporting.current) return;
    exporting.current = true;
    try {
      const file = await galleryFile(ctx,item,asset,signal);
      if (!signal.aborted && !downloadArtifact(ctx.downloads,...file)) throw Error("当前环境无法下载文件");
    } finally { exporting.current = false; }
  });
  const redrawn = res => run(async signal => {
    if (signal.aborted) return;
    verifyGalleryAsset(res, {id:item.id, image:item.id, project:ctx.pid});
    asset.setThumb(gallerySvg({scienceChat:asset.thumb?.owner,...res}, item.version));
    ctx.notify({tone:"ok", text:"已按鼠标拖框选区完成局部重绘并更新版本链。"});
  });
  return {thumb:asset.thumb, lightbox, preview, download, redrawn, close:()=>setLightbox(false)};
}

function reserveFigure(attempt, kind, prompt) {
  const key = JSON.stringify([kind, prompt]);
  if (attempt.current?.busy) return null;
  const intent = attempt.current?.key === key ? attempt.current.intent : makeIntent();
  attempt.current = {key, intent, busy:true};
  return intent;
}

function useFigureCreation({pid, request, writable, onRefreshFigures = () => {}}, notify, refresh) {
  const [genPrompt, setGenPrompt] = React.useState("");
  const [genKind, setGenKind] = React.useState("vector");
  const [showGen, setShowGen] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const attempt = React.useRef(null), live = React.useRef(true);
  React.useLayoutEffect(() => {
    live.current = true;
    return () => {live.current = false;};
  }, []);
  async function createFigure(e) {
    e.preventDefault();
    const prompt = genPrompt.trim();
    if (!writable || !prompt) return;
    const intent = reserveFigure(attempt, genKind, prompt);
    if (!intent) return;
    setBusy(true);
    notify(null);
    try {
      await submitGalleryFigure(request, pid, genKind, prompt, intent);
      if (!live.current) return;
      attempt.current = null;
      setGenPrompt("");
      setShowGen(false);
      notify({tone:"ok", text:"已提交图件生成请求，正在刷新工程图库…"});
      refresh(n=>n+1);
      onRefreshFigures();
    } catch (err) {
      if (live.current) notify({tone:"error",text:err.message});
    } finally {
      if (attempt.current) attempt.current.busy = false;
      if (live.current) setBusy(false);
    }
  }
  return {genPrompt, setGenPrompt, genKind, setGenKind, showGen, setShowGen, busy, createFigure};
}

async function submitGalleryFigure(request, project, kind, prompt, intent) {
  const op = kind === "vector" ? "new-vector" : "generate-image";
  const res = await request(op, {project, intent, prompt});
  verifyGalleryAsset(res, {project,id:intent});
  if (res.id !== intent) throw Error("未确认生成的图件，请重试");
  if (kind === "raster" && res.state !== "ready")
    throw Error(res.detail || "图件暂未生成，请检查生图任务状态。");
}

function FigureGallery(ctx) {
  const [banner, notify] = React.useState(null);
  const [revision, refresh] = React.useState(0);
  const vectors = useGalleryVectors(ctx, revision, notify);
  const options = {...ctx, writable:Boolean(ctx.pid && ctx.request) && ctx.writable !== false, notify};
  const controls = useFigureCreation(options, notify, refresh);
  const merged = galleryItems(vectors, ctx.figures || []);
  return h("section", {"data-figure-archive-gallery":"true",className:"sciauto-rail-card space-y-3 text-xs"},
    galleryHeader(options, controls, merged.length),
    banner && galleryNotice(banner),
    options.writable && controls.showGen && galleryForm(controls),
    merged.length
      ? h("div",{className:"sciauto-figure-grid"},merged.map(item=>h(GalleryCard,{key:item.identity, item, ctx:options})))
      : h(EmptyStateGraphic, {kind:"figures",title:"暂无图表"}));
}

function galleryHeader({writable,onInsertPrompt},{showGen,setShowGen},count) {
  return h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex items-center gap-2" },
        h("span", { className: "sciauto-icon-badge" }, h(ChartSvg, { className: "size-3.5" })),
        h("h2", { className: "font-semibold text-foreground" }, `项目图表 (${count})`),
      ),
      h(
        "div",
        { className: "flex items-center gap-1.5" },
        writable &&
          h(
            Button,
            { size: "sm", variant: "secondary", onClick: () => setShowGen((v) => !v), className: "rounded-full gap-1" },
            h(PlusSvg, { className: "size-3" }),
            showGen ? "收起" : "新建图表",
          ),
        onInsertPrompt &&
          h(
            Button,
            {
              size: "sm",
              variant: "outline",
              onClick: () => onInsertPrompt("请读取项目数据绘制矢量对比图并保存复现脚本。"),
              className: "rounded-full",
            },
            "对话绘图",
          ),
      ),
    );
}

function galleryNotice({tone,text}) {
  const error = tone === "error";
  return h("p",{role:error?"alert":"status",
    className:"rounded-lg px-3 py-1.5 "+(error?"sciauto-banner-error":"sciauto-banner-ok")}, text);
}

function galleryForm({genPrompt,setGenPrompt,genKind,setGenKind,busy,createFigure}) {
  return h(
    "form",
    { onSubmit: createFigure, className: "space-y-2 rounded-xl border bg-background/80 p-3" },
    h(
      "div",
      { className: "flex items-center gap-2" },
      h(
        StudioSelect,
        { value: genKind, disabled: busy, onChange: (e) => setGenKind(e.target.value), className: "text-xs" },
        h("option", { value: "vector" }, "可编辑 SVG 学术矢量机制图"),
        h("option", { value: "raster" }, "高分辨率概念示意图 (PNG)"),
      ),
      h("input", {
        "aria-label": "图件生成描述",
        required: true, disabled: busy,
        value: genPrompt,
        onChange: (e) => setGenPrompt(e.target.value),
        placeholder: "描述机制框图、网络架构或实验装置结构…",
        className: "min-w-0 flex-1 text-xs",
      }),
      h(Button, { type: "submit", size: "sm", variant: "default", disabled: busy || !genPrompt.trim(), className: "rounded-full" }, busy ? "生成中…" : "生成"),
    ),
  );
}

function GalleryCard({ctx,item}) {
  const model = useGalleryCard(ctx,item);
  const title = item.title || item.prompt || item.id;
  return h(React.Fragment,null,
    galleryTile(ctx,item,title,model),
    model.lightbox && model.thumb && galleryModal(ctx,item,model));
}

function galleryMetadata(item, thumb) {
  const version = thumb?.version || item.version;
  return [item.isVector ? "SVG" : "PNG", version && "v:" + String(version).slice(0,8), item.createdAt].filter(Boolean).join(" · ");
}

function galleryTile(ctx,item,title,{thumb,download,preview}) {
  return h(
    "article",
    { "data-figure-card": item.id, className: "flex flex-col justify-between gap-2 rounded-xl border bg-background/80 p-2.5" },
    h(
      "div",
      { className: "space-y-1.5" },
      h(
        "button",
        {
          type: "button",
          "aria-label": `放大预览图件 ${title}`,
          onClick: preview,
          className: "sciauto-figure-thumb cursor-pointer",
        },
        thumb?.src
          ? h("img", { src: thumb.src, alt: title })
          : h(
              "div",
              { className: "flex flex-col items-center gap-1 text-muted-foreground" },
              h(ChartSvg, { className: "size-6" }),
              h("span", { className: "font-mono text-[10px]" }, item.isVector ? "SVG 矢量图件" : "位图资产"),
            ),
      ),
      h("strong", { className: "block truncate text-foreground" }, title),
      h(
        "span",
        { className: "block truncate font-mono text-[10px] text-muted-foreground" },
        galleryMetadata(item, thumb),
      ),
    ),
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-1 pt-1 border-t" },
      h(
        Button,
        { size: "sm", variant: "ghost", onClick: preview, className: "h-6 px-2 text-[11px]" },
        h(EyeSvg, { className: "size-3" }),
        "灯箱",
      ),
      h(
        Button,
        { size: "sm", variant: "outline", onClick: download, className: "h-6 rounded-full px-2 text-[11px]" },
        h(PackageZipSvg, { className: "size-3" }),
        thumb?.owner ? ".figure 包" : "导出",
      ),
      (thumb?.owner || (item.isVector && !thumb)) && h("small",{className:"text-xs text-muted-foreground"},archiveNotice),
    ),
  );
}

function galleryModal({project,session,writable,request,onInsertPrompt},lightbox,{thumb,download,redrawn,close}) {
  return h(
    ModalDialog,
    {
      open: true,
      title: `图件高清检视与局部重绘 · ${lightbox.title || lightbox.prompt || lightbox.id}`,
      subtitle: `资产 ID: ${lightbox.id}${thumb.version ? ` · 版本 ${thumb.version}` : ""}`,
      maxWidth: "50rem",
      headerExtra: h(
        Button,
        { size: "sm", variant: "secondary", onClick: download, className: "rounded-full gap-1" },
        h(PackageZipSvg, { className: "size-3.5" }),
        thumb.owner ? "下载复算包（含原始数据）" : "下载原图",
      ),
      onClose: close,
    },
    h(
      "div",
      { className: "space-y-3" },
      h(InteractiveSvgRedrawStage, {
        project,
        session,
        figureItem: lightbox,
        svgText: thumb.svg || "",
        imageSrc: thumb.src || "",
        version: thumb.version || lightbox.version || "",
        writable,
        request,
        onInsertPrompt,
        onRedrawn: redrawn,
      }),
      thumb.svg &&
        h(
          "details",
          { className: "sciauto-disclosure" },
          h("summary", null, "检视底层 SVG 矢量源码"),
          h("pre", { className: "sciauto-code-block max-h-40 whitespace-pre-wrap" }, thumb.svg),
        ),
    ),
  );
}
