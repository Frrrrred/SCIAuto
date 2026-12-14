// Clean-Room MIT Git Topology Panel, Support Tickets Desk & Scientific Resource Catalog for SCIAuto Open Shell.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { GitBranchSvg, RefreshSvg, PlusSvg, CloseXSvg, SendPromptSvg, DatabaseSvg, AtomSvg,
  CubeSvg, BookSvg } from "./sciauto-icons.js";
import { makeIntent, readFileAsBase64, triggerBlobDownload } from "../api/rpc-client.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const CONFLICT_CODES = new Set(["DD", "AU", "UD", "UA", "DU", "AA", "UU"]);
const stripBranchRef = (name = "") => String(name).replace(/^refs\/(?:heads|tags|remotes)\//, "");

const gitButton = (text,onClick,disabled=false,variant="ghost") =>
  h(Button,{type:"button",size:"sm",variant,disabled,onClick},text);
const gitMessage = (message,role="status") =>
  h("p",{role,className:"rounded-lg px-2.5 py-1 text-[11px] "+(role==="alert"?"sciauto-banner-error":"text-muted-foreground")},message);
const validPath = value => typeof value==="string" && value.length>0;
const validArray = (rows,valid) => Array.isArray(rows) && rows.every(valid);
const validBranch = row => validPath(row?.ref) && row.ref.startsWith("refs/heads/");
const validHead = head => validPath(head?.branch) || validPath(head?.hash);
const validRow = row => validPath(row?.path) && typeof row.xy==="string" && row.xy.length===2 &&
  (row.from==null || validPath(row.from));
const validCommit = row => validPath(row?.hash) && typeof row.message==="string" &&
  Array.isArray(row.parents) && Array.isArray(row.refs) && row.refs.every(validPath);

function readPage(data,previous) {
  if (data?.repo===false && !previous) return data;
  if (data?.repo!==true || !validHead(data.head) || !validArray(data.branches,validBranch) ||
      !validArray(data.changes,validRow)) throw Error("Git 工作区回执不完整，请刷新");
  return mergeHistory(data,previous);
}

function checkHistory(page) {
  if (!validArray(page.commits,validCommit) || typeof page.hasMore!=="boolean")
    throw Error("提交历史回执不完整，请刷新");
  if (page.hasMore && (!validPath(page.anchor) || !page.commits.length)) throw Error("缺少提交历史分页标识，请刷新");
}

function mergeHistory(page,previous) {
  checkHistory(page);
  if (previous && previous.anchor!==page.anchor) throw Error("提交历史已变化，请刷新");
  const commits = previous ? previous.commits.concat(page.commits) : page.commits;
  if (new Set(commits.map(c=>c.hash)).size!==commits.length)
    throw Error("提交历史页重复或缺失，请刷新");
  return { ...(previous || page), commits, hasMore:page.hasMore };
}

function buildChangeTree(changes) {
  const directory = name => ({ name, children:[], folders:new Map() });
  const root = directory("");
  for (const change of changes) {
    let node = root;
    for (const name of change.path.split("/").slice(0,-1)) {
      if (!node.folders.has(name)) {
        const child = directory(name);
        node.folders.set(name,child);
        node.children.push(child);
      }
      node = node.folders.get(name);
    }
    node.children.push(change);
  }
  return root.children;
}

function changeNodes(nodes) {
  return nodes.map(row=>row.children ?
    h("li",{key:"dir:"+row.name,className:"space-y-1"},
      h("details",{open:true,className:"sciauto-disclosure"},h("summary",null,row.name),
        h("ul",{className:"pl-3 space-y-0.5"},changeNodes(row.children)))) :
    h("li",{key:"file:"+row.path,"data-path":row.path,className:"flex items-center justify-between gap-2 py-0.5"},
      h("span",{className:"min-w-0 flex-1 truncate font-mono text-[11px]"},row.from ? row.from+" → "+row.path : row.path),
      h("code",{"aria-label":"Git 状态",className:"sciauto-chip font-mono text-[10px] whitespace-pre"},row.xy)));
}

function ChangeRows({rows,tree}) {
  if (!rows.length) return gitMessage("没有匹配的变更文件");
  const conflicts=[],other=[];
  for (const row of rows) (CONFLICT_CODES.has(row.xy)?conflicts:other).push(row);
  return h(React.Fragment,null,
    conflicts.length>0 && h("div",{role:"alert",className:"rounded-lg px-2 py-1.5 sciauto-banner-error space-y-1"},
      h("strong",{className:"block"},"合并冲突 ("+conflicts.length+")"),
      conflicts.map(row=>h("div",{key:row.path,className:"font-mono text-[11px]"},row.xy+" · "+row.path))),
    h("ul",{className:"max-h-40 space-y-0.5 overflow-y-auto"},changeNodes(tree?buildChangeTree(other):other)));
}

function GitChanges({rows}) {
  const [filter,setFilter]=React.useState(""), [tree,toggle]=React.useState(false);
  const term=filter.trim().toLowerCase();
  const matched=React.useMemo(()=>term ? rows.filter(r=>r.path.toLowerCase().includes(term) ||
    r.from?.toLowerCase().includes(term)) : rows,[rows,term]);
  return h("div",{className:"space-y-1.5 rounded-lg border p-2"},
    h("div",{className:"flex items-center justify-between gap-2"},h("strong",null,"工作区更改 ("+rows.length+")"),
      rows.length>0 && gitButton(tree?"列表视图":"树状视图",()=>toggle(v=>!v))),
    rows.length>6 && h("input",{"aria-label":"筛选 Git 变更文件",placeholder:"筛选路径…",value:filter,
      onChange:e=>setFilter(e.target.value),className:"w-full text-xs"}),
    rows.length ? h(ChangeRows,{rows:matched,tree}) : gitMessage("工作区干净，无未提交改动。"));
}

// Each mounted read belongs to one session, revision or comparison. Closing it releases its patch.
function GitRead({load,show}) {
  const [state,set]=React.useState(null), [attempt,retry]=React.useState(0);
  React.useEffect(()=>{
    let active=true;
    Promise.resolve().then(load).then(value=>{ if(active) set({value}); },
      err=>{ if(active) set({error:err?.message || "Git 读取失败"}); });
    return ()=>{active=false;};
  },[attempt]);
  if (!state) return gitMessage("读取中…");
  if (state.error) return h("div",null,gitMessage(state.error,"alert"),gitButton("重试",()=>{set(null);retry(n=>n+1);}));
  return show(state.value);
}

const validEndpoint = entry => validPath(entry?.kind) && (entry.kind!=="text" || typeof entry.text==="string");
const validCount = n => Number.isSafeInteger(n) && n>=0;
function checkedPatch(value) {
  if (!validEndpoint(value?.before) || !validEndpoint(value.after)) throw Error("文件补丁回执不完整");
  if (validPath(value.notice)) return value;
  if (!value.diff || !validCount(value.diff.added) || !validCount(value.diff.removed))
    throw Error("文件补丁统计不完整");
  return value;
}

function gitVersion(label,entry) {
  return h("details",{open:true,className:"sciauto-disclosure"},
    h("summary",null,label+" · "+(entry.sha || entry.oid || (entry.kind==="missing"?"无此文件":entry.kind))),
    entry.kind==="text" && h("pre",{className:"sciauto-code-block max-h-32 whitespace-pre-wrap"},entry.text));
}

function gitPatch({before,after,notice,diff}) {
  return h("div",{className:"space-y-1 break-all"},
    gitMessage(notice || "新增 "+diff.added+" 行，删除 "+diff.removed+" 行"),
    gitVersion("比较前",before),gitVersion("比较后",after));
}

function PatchPaths({read,paths}) {
  const [selected,choose]=React.useState("");
  if (!paths.length) return gitMessage("没有变更文件");
  return h("div",{className:"space-y-1"},paths.map(path=>h("div",{key:path},
    h("button",{type:"button",className:"font-mono underline","aria-expanded":selected===path,
      onClick:()=>choose(old=>old===path?"":path)},path),
    selected===path && h(GitRead,{load:async()=>checkedPatch(await read(path)),show:gitPatch}))));
}

function GitFiles({ctx,revision,right,left}) {
  const read=path=>revision ? ctx.chatRpc("git-commit-version",{revision,path}) : ctx.chatRpc("git-compare",{right,left,path});
  async function list() {
    const data=await read("");
    if (revision && data?.revision!==revision) throw Error("提交版本不符，请重新读取");
    if (!Array.isArray(data?.paths) || !data.paths.every(validPath)) throw Error("变更文件列表不完整");
    return data.paths;
  }
  return h(GitRead,{load:list,show:paths=>h(PatchPaths,{read,paths})});
}

const snapshotId = id => typeof id==="string" && /^[0-9a-f]{64}$/.test(id);
const snapshotLabel = row => row.created+" UTC · "+row.id.slice(0,10);
function snapshotSelect(label,value,choose,empty,items) {
  return h("label",{className:"block"},label,h(StudioSelect,{"aria-label":label,value,onChange:e=>choose(e.target.value),className:"text-xs ml-2"},
    h("option",{value:""},empty),items.map(row=>h("option",{key:row.id,value:row.id},snapshotLabel(row)))));
}

function SnapshotList({ctx,items}) {
  const [right,choose]=React.useState(""), [left,compare]=React.useState("");
  if (!items.length) return null;
  return h("div",{className:"sciauto-subtle-box space-y-1 text-[11px]"},
    h("strong",{className:"block text-foreground"},"会话 Git 快照 ("+items.length+")"),
    h("div",{className:"font-mono text-muted-foreground"},snapshotLabel(items[0])),
    ctx.saved && gitMessage("已保存快照 · "+ctx.saved.slice(0,10)),
    snapshotSelect("查看快照",right,id=>{choose(id);compare("");},"选择快照",items),
    right && snapshotSelect("比较基准",left,compare,"该快照的 HEAD",items.filter(row=>row.id!==right)),
    right && h(GitFiles,{key:right+"/"+left,ctx,right,left}));
}

async function readSnapshots(ctx) {
  const items=await ctx.chatRpc("git-snapshots");
  if (!Array.isArray(items) || !items.every(r=>snapshotId(r?.id) && validPath(r.created))) throw Error("快照列表不完整");
  if (ctx.saved && !items.some(row=>row.id===ctx.saved)) throw Error("未能核对快照回执，请刷新列表");
  return items;
}

function CommitInfo({ctx,row}) {
  const [open,toggle]=React.useState(false);
  return h("div",{className:"mt-1.5 space-y-1 pl-5 text-[11px] text-muted-foreground"},
    h("div",{className:"font-mono"},row.author+" · "+row.date),
    row.refs.length>0 && h("div",{className:"font-mono text-foreground"},row.refs.map(stripBranchRef).join(" · ")),
    ctx.chat && gitButton(open?"收起提交补丁":"查看提交补丁",()=>toggle(v=>!v)),
    open && h(GitFiles,{ctx,revision:row.hash}));
}

function CommitRow({ctx,row,expanded,select}) {
  const merge=row.parents.length>1;
  return h("li",{"data-commit":row.hash,className:"rounded-lg border p-1.5"},
    h("button",{type:"button","aria-expanded":expanded,onClick:()=>select(expanded?"":row.hash),
      className:"flex w-full items-center gap-2 text-left"},
      h("svg",{width:14,height:18,viewBox:"0 0 14 18","aria-hidden":"true",className:"shrink-0"},
        h("line",{x1:7,y1:0,x2:7,y2:18,stroke:"currentColor",strokeOpacity:0.35,strokeWidth:1.5}),
        h("circle",{cx:7,cy:9,r:merge?4:3,fill:merge?"transparent":"currentColor",stroke:"currentColor",strokeWidth:1.5})),
      h("span",{className:"min-w-0 flex-1 truncate font-medium text-foreground"},row.message || "(无提交说明)"),
      h("code",{className:"font-mono text-[10px] text-muted-foreground"},row.hash.slice(0,7))),
    expanded && h(CommitInfo,{ctx,row}));
}

function GitHistory({ctx}) {
  const [selected,select]=React.useState("");
  const {commits,hasMore,branches}=ctx.page;
  return h("div",{className:"space-y-1.5 rounded-lg border p-2"},
    h("div",{className:"flex items-center justify-between gap-2"},h("strong",null,"提交历史"),
      h(StudioSelect,{"aria-label":"Git 历史范围",value:ctx.scope,onChange:e=>ctx.switchTo(e.target.value),className:"text-xs"},
        h("option",{value:"auto"},"当前分支"),h("option",{value:"all"},"全部引用"),
        branches.map(b=>h("option",{key:b.ref,value:b.ref},stripBranchRef(b.ref))))),
    !commits.length && gitMessage("尚无提交记录。"),
    h("ol",{className:"max-h-56 space-y-1 overflow-y-auto"},commits.map(row=>
      h(CommitRow,{key:row.hash,ctx,row,expanded:selected===row.hash,select}))),
    hasMore && gitButton("加载更多提交",()=>performGit(ctx,"next"),ctx.busy));
}

function trackingLabel(head) {
  if (!head.upstream) return "";
  const ref=stripBranchRef(head.upstream);
  return head.upstreamGone ? ref+" 已移除" : ref+" · 领先 "+head.ahead+" · 落后 "+head.behind;
}

const operationNames={merge:"合并",rebase:"变基","cherry-pick":"拣选提交",revert:"还原提交"};
const branchName = head => head?.branch || head?.hash?.slice(0,8) || "Git 版本控制";
function GitTitle({ctx}) {
  const {head,state}=ctx.page || {};
  return h("div",{className:"flex flex-wrap items-center justify-between gap-1.5"},
    h("span",{className:"inline-flex items-center gap-1.5 font-semibold text-foreground"},
      h(GitBranchSvg,{className:"size-3.5 text-muted-foreground"}),branchName(head)),
    h("div",{className:"flex items-center gap-1"},
      ctx.canSave && gitButton("存快照",()=>performGit(ctx,"capture"),ctx.busy,"secondary"),
      h(Button,{size:"icon-sm",variant:"ghost","aria-label":"刷新 Git",disabled:ctx.busy,onClick:()=>ctx.switchTo(ctx.scope)},
        h(RefreshSvg,{className:"size-3.5"}))),
    head && (state || head.upstream) && gitMessage([operationNames[state],trackingLabel(head)].filter(Boolean).join(" · ")));
}

async function fetchGit(ctx,previous) {
  const data=await ctx.request("git-view",{project:ctx.project,scope:ctx.scope,skip:previous?.commits.length || 0,anchor:previous?.anchor || ""});
  return readPage(data,previous);
}

async function captureGit(ctx) {
  if (!ctx.canSave) return;
  ctx.update({saved:""});
  const receipt=await ctx.chatRpc("git-capture");
  if (!snapshotId(receipt?.id)) throw Error("快照回执不完整，请刷新列表");
  if (ctx.live()) ctx.switchTo(ctx.scope,receipt.id);
}

async function performGit(ctx,action) {
  const {guard,update}=ctx;
  if (!ctx.current() || guard.locked) return;
  guard.locked=true;
  update({busy:true,error:""});
  try {
    if (action==="capture") return await captureGit(ctx);
    const page=await fetchGit(ctx,action==="next"?ctx.page:null);
    update({page});
  } catch (err) {
    update({error:err?.message || "Git 操作失败，请刷新"});
  } finally {
    guard.locked=false;
    update({busy:false});
  }
}

function GitView(props) {
  const [state,set]=React.useState({busy:true});
  const guard=React.useRef({}).current;
  const {project,chat,writable,request}=props;
  const ctx={...props,...state,guard,live:()=>guard.live,
    canSave:writable && chat && state.page?.repo,
    update:patch=>{if(guard.live)set(prev=>({...prev,...patch}));},
    chatRpc:(op,body)=>request(op,{project,chat,...body})};
  ctx.current=()=>guard.live && guard.latest===ctx;
  guard.latest=ctx;
  React.useLayoutEffect(()=>{
    guard.live=true;
    performGit(ctx,"initial");
    return ()=>{guard.live=false;};
  },[]);
  return h(React.Fragment,null,h(GitTitle,{ctx}),state.error && gitMessage(state.error,"alert"),h(GitBody,{ctx}));
}

function GitBody({ctx}) {
  if (!ctx.page) {
    if (ctx.busy) return gitMessage("正在检测 Git 仓库…");
    return ctx.scope!=="auto" && gitButton("返回当前分支",()=>ctx.switchTo("auto"));
  }
  if (!ctx.page.repo) return gitMessage("当前工程尚未初始化 Git 仓库，可使用「历史快照」执行本地检查点回退。");
  return h(React.Fragment,null,
    ctx.chat && h(GitRead,{load:()=>readSnapshots(ctx),show:items=>h(SnapshotList,{ctx,items})}),
    h(GitChanges,{rows:ctx.page.changes}),h(GitHistory,{ctx}));
}

function GitDesk({project,chat,writable,request}) {
  const [view,set]=React.useState({scope:"auto",version:0});
  function switchTo(scope,saved="") {
    set(prev=>({scope,saved,version:prev.version+1}));
  }
  return h(GitView,{key:view.version,...view,project,chat,writable,request,switchTo});
}

export function OpenGitPanel({project,session,writable=true,request}) {
  const pid=project?.id,chat=session?.id || "";
  return h("section",{"data-open-git-panel":"true","aria-label":"Git 版本控制",className:"space-y-2.5 text-xs"},
    pid && request ? h(GitDesk,{key:JSON.stringify([pid,chat]),project:pid,chat,writable:writable && project.role!=="reader",request})
      : gitMessage("请先连接工程，再查看 Git 记录。"));
}

const TICKET_STATUS_LABELS = { open:"处理中", closed:"已结单", pending:"待投递" };
const ticketId = value => typeof value === "string" && /^[a-f0-9]{32}$/.test(value);
const positive = value => Number.isSafeInteger(value) && value > 0;
const delivered = row => ticketId(row?.id) && positive(row.seq);
const ticketAction = (text, onClick, disabled = false, variant = "outline") =>
  h(Button, { type:"button", size:"sm", variant, onClick, disabled, className:"rounded-full" }, text);

function ticketOptions(value) {
  const types = value?.types;
  if (!Array.isArray(types) || !types.length || !types.every(t => t?.id && t.label) ||
      ![value.maxFiles,value.maxFileBytes,value.maxTitle,value.maxContent].every(positive))
    throw Error("无法确认工单设置，请刷新重试");
  return value;
}

function validContent(item) {
  return typeof item.content === "string" && Array.isArray(item.attachments) &&
    item.attachments.every(f => typeof f?.name === "string" && Number.isSafeInteger(f.size) && f.size >= 0);
}

function validTicket(row) {
  if (!ticketId(row?.intent) || typeof row.title !== "string" || !validContent(row)) return false;
  if (row.status === "pending") return row.id === null;
  return delivered(row) && ["closed","open"].includes(row.status);
}

const validReply = m => ticketId(m?.id) && ["admin","user"].includes(m.role) && validContent(m);

function checkThread(thread, expected) {
  if (!["open","closed"].includes(thread?.status) || !Array.isArray(thread.messages) ||
      !thread.messages.every(validReply))
    throw Error("工单详情不完整，请刷新重试");
  if (expected && !thread.messages.some(m => m.id === expected && m.role === "user"))
    throw Error("尚未读到已提交的回复，请刷新核对");
  return thread;
}

function selectedTicket(rows, target) {
  if (!target) return null;
  const row = rows.find(t => t.id === target.id);
  if (!row || row.intent !== target.intent || row.seq !== target.seq) throw Error("未能核对工单回执，请刷新重试");
  return row;
}

async function loadOptions(ctx) {
  if (!ctx.writable) return;
  const revision = ++ctx.guard.config;
  ctx.update({ options:null, optionsError:"" });
  try {
    const options = ticketOptions(await ctx.rpc("options"));
    if (revision === ctx.guard.config) ctx.update({ options, optionsError:"" });
  } catch (e) {
    if (revision === ctx.guard.config) ctx.update({ options:null, optionsError:e.message });
  }
}

async function readTickets(ctx, target, expected = null) {
  const seq = ++ctx.guard.serial;
  ctx.update({ target, expected, loading:true, loadError:"", thread:null, row:null });
  try {
    const rows = await ctx.rpc("list");
    if (!ctx.current(seq)) return;
    if (!Array.isArray(rows) || !rows.every(validTicket)) throw Error("工单列表不完整，请刷新重试");
    const row = selectedTicket(rows, target);
    const thread = row && checkThread(await ctx.rpc("thread", { receipt:row.id }), expected);
    if (ctx.current(seq)) ctx.update({ rows, row, thread, loading:false, expected:null });
  } catch (e) {
    if (ctx.current(seq)) ctx.update({ rows:null, loadError:e.message, loading:false });
  }
}

async function markTicket(ctx, last) {
  if (!ctx.current(ctx.serial) || globalThis.document?.visibilityState === "hidden") return;
  const receipt = ctx.row.id;
  try {
    const result = await ctx.rpc("seen", { receipt, last });
    if (result?.seen !== last) throw Error("未能确认工单已读状态");
  } catch (e) {
    if (ctx.current(ctx.serial)) ctx.update({ error:e.message });
  }
}

function useTickets({ pid, request, writable }) {
  const [state, set] = React.useState({ filter:"all", rows:null, target:null, drafts:{} });
  // Drafts belong to the project. In-flight operations belong to this authorization only.
  const guard = React.useMemo(() => ({ live:false, serial:0, config:0, locked:false }), [pid,request,writable]);
  const ctx = { ...state, guard, writable, serial:guard.serial, options:writable ? state.options : null,
    current:seq => guard.live && guard.serial === seq,
    update:patch => { if (guard.live) set(prev => ({ ...prev, ...patch })); },
    rpc:(op,fields) => request("ticket-" + op, { project:pid, ...fields }),
  };
  React.useLayoutEffect(() => {
    guard.live = true;
    ctx.update({ busy:false, options:null, optionsError:"", notice:"", error:"" });
    loadOptions(ctx);
    readTickets(ctx,ctx.target,ctx.expected);
    return () => { guard.live = false; };
  }, [guard]);
  React.useEffect(() => {
    const last = ctx.thread?.messages.at(-1)?.id;
    if (last && ctx.writable && ctx.row.unread) markTicket(ctx,last);
  }, [ctx.thread]);
  return ctx;
}

function checkAttachments(files, limits) {
  if (files.length > limits.maxFiles || files.some(f => f.size > limits.maxFileBytes))
    throw Error("附件最多 " + limits.maxFiles + " 个，单个不超过 " + limits.maxFileBytes + " 字节");
}

function checkTicketTitle(title, type, limits) {
  if (!limits.types.some(t=>t.id === type)) throw Error("工单设置已更新，请重新选择工单类型");
  if (!title || [...title].length > limits.maxTitle) throw Error("请输入工单标题，最多 " + limits.maxTitle + " 字");
}

function checkDraft(draft, reply, limits) {
  const title = draft.title.trim(), content = draft.content.trim();
  if (!reply) checkTicketTitle(title,draft.type,limits);
  if ([...content].length > limits.maxContent || (!content && !(reply && draft.files.length)))
    throw Error("请填写说明，最多 " + limits.maxContent + " 字");
  checkAttachments(draft.files,limits);
  return { title, content };
}

async function deliverTicket(ctx, intent) {
  let receipt;
  try {
    receipt = await ctx.rpc("send", { intent });
    if (!delivered(receipt)) throw Error("未收到有效工单回执，请核对投递记录");
  } catch (e) {
    if (!ctx.current(ctx.serial)) return;
    ctx.update({ error:e.message, filter:"all" });
    await readTickets(ctx,null);
    return;
  }
  if (!ctx.current(ctx.serial)) return;
  ctx.update({ notice:"已收到工单回执 #" + receipt.seq, filter:"all", composing:false });
  await readTickets(ctx,{...receipt,intent});
}

async function postTicket(ctx, draft) {
  const { title, content } = checkDraft(draft,ctx.row,ctx.options);
  const attachments = await Promise.all(draft.files.map(async f => ({name:f.name,data:await readFileAsBase64(f)})));
  if (!ctx.current(ctx.serial)) return;
  const intent = draft.intent;
  if (ctx.row) {
    const ack = await ctx.rpc("reply", { receipt:ctx.row.id, intent, content, attachments });
    if (!ticketId(ack?.id)) throw Error("未收到有效回复回执，请核对或重试");
    if (!ctx.current(ctx.serial)) return;
    ctx.update({ drafts:{...ctx.drafts,[ctx.row.id]:null}, notice:"已收到回复回执" });
    return readTickets(ctx,ctx.row,ack.id);
  }
  const payload = { title, content, type:draft.type, attachments };
  const ack = await ctx.rpc("prepare", { intent, draft:payload });
  if (ack?.intent !== intent) throw Error("工单准备回执不符，请核对或重试");
  if (!ctx.current(ctx.serial)) return;
  ctx.update({ drafts:{...ctx.drafts,new:null}, composing:false });
  return deliverTicket(ctx,intent);
}

async function writeTicket(ctx, action) {
  const g = ctx.guard;
  if (!ctx.writable || !ctx.current(ctx.serial) || g.locked) return;
  g.locked = true;
  ctx.update({ busy:true, error:"", notice:"" });
  try { await action(); }
  catch (e) { ctx.update({ error:e.message }); }
  finally { g.locked = false; ctx.update({ busy:false }); }
}

async function attachmentBytes(file, value) {
  if (value?.name !== file.name || value.sha256 !== file.sha256 || typeof value.data !== "string")
    throw Error("附件回执与记录不符");
  const bytes = Uint8Array.from(atob(value.data), c => c.charCodeAt(0));
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
  if (bytes.length !== file.size || Array.from(hash, b=>b.toString(16).padStart(2,"0")).join("") !== file.sha256)
    throw Error("附件内容与原始记录不符");
  return bytes;
}

async function downloadTicket(ctx, file, index, reply) {
  const method = reply ? "reply-file" : "file";
  try {
    const value = await ctx.rpc(method, {receipt:ctx.row.id,index,...(reply && {reply})});
    const bytes = await attachmentBytes(file,value);
    if (ctx.current(ctx.serial) && !triggerBlobDownload(file.name,new Blob([bytes]))) throw Error("无法启动附件下载");
  } catch (e) {
    if (ctx.current(ctx.serial)) ctx.update({ error:e.message });
  }
}

function TicketMessage({ ctx, item, reply }) {
  return h("div", { className:"space-y-1 rounded-lg border p-2" },
    reply && h("span", { className:"font-semibold" }, item.role === "admin" ? "技术支持" : "我的回复"),
    h("p", { className:"whitespace-pre-wrap break-all" }, item.content),
    item.attachments?.map((file,index) => h(Button, { key:index, size:"sm", variant:"outline",
      onClick:() => downloadTicket(ctx,file,index,reply) }, file.name + " · " + file.size + " B")));
}

function TicketFields({ options, draft, edit, busy }) {
  return h(React.Fragment, null,
    h(StudioSelect, { "aria-label":"工单类型", value:draft.type, disabled:busy, className:"w-full text-xs",
      onChange:e => edit({ type:e.target.value }) },
      options.types.map(t=>h("option", { key:t.id, value:t.id }, t.label))),
    h("input", { "aria-label":"工单标题", required:true, disabled:busy, value:draft.title, className:"w-full text-xs",
      placeholder:"简述问题或科研软件需求…", onChange:e => edit({ title:e.target.value }) }));
}

function chooseAttachments(e, draft, edit, ctx) {
  const items = Array.from(e.target.files || []);
  e.target.value = "";
  if (!items.length) return;
  const files = draft.files.concat(items);
  try { checkAttachments(files,ctx.options); edit({files}); }
  catch (problem) { ctx.update({ error:problem.message }); }
}

function TicketEditor({ ctx, reply = false }) {
  const { options, busy } = ctx;
  const key = ctx.row?.id || "new";
  const draft = ctx.drafts[key] || { title:"", content:"", files:[], type:options.types[0].id };
  const edit = patch => ctx.update({ drafts:{...ctx.drafts,[key]:{ ...draft,...patch,intent:makeIntent() }}, error:"" });
  const submit = event => {
    event.preventDefault();
    writeTicket(ctx,() => postTicket(ctx,draft));
  };
  const [label,rows,placeholder,sendLabel] = reply ? ["工单补充回复",2,"输入补充说明…","发送"] : ["工单详细说明",3,"附上复现步骤、环境信息或预期结果…","提交工单"];
  return h("form", { onSubmit:submit, className:"sciauto-drawer-card space-y-2" },
    !reply && h(TicketFields, { options, draft, edit, busy }),
    h("textarea", { "aria-label":label, required:!reply, rows, disabled:busy,
      value:draft.content, placeholder,
      onChange:e => edit({ content:e.target.value }), className:"w-full text-xs" }),
    h("div", { className:"flex flex-wrap items-center justify-between gap-2" },
      h("label", { className:"sciauto-btn sciauto-btn-outline sciauto-btn-sm cursor-pointer" }, "添加附件",
        h("input", { type:"file", "aria-label":"工单附件", hidden:true, multiple:true, disabled:busy, onChange:e=>chooseAttachments(e,draft,edit,ctx) })),
      h(Button, { type:"submit", size:"sm", variant:"default", disabled:busy, className:"rounded-full" },
        busy ? "投递中…" : sendLabel)),
    draft.files.map((file,i) => h("div", { key:i }, file.name," ",
      ticketAction("移除",() => edit({files:draft.files.filter((_,index)=>i!==index)}),busy,"ghost"))));
}

function TicketThread({ ctx }) {
  const { row, thread } = ctx;
  return h("div", { className:"space-y-2 rounded-xl border p-3" },
    h("strong",null,"#" + row.seq + " " + row.title),
    h("p",null,TICKET_STATUS_LABELS[thread.status]),
    h(TicketMessage,{ ctx, item:row }),
    thread.messages.map(m=>h(TicketMessage,{ key:m.id, ctx, item:m, reply:m.id })),
    ctx.writable && thread.status === "closed" && h("p",null,"此工单已结单，发送回复将重新开启。"),
    ctx.options && h(TicketEditor,{ ctx, reply:true }));
}

function TicketList({ ctx }) {
  const rows = ctx.rows.filter(r=>ctx.filter === "all" || r.status === ctx.filter);
  if (!rows.length) return h("p", { className:"py-3 text-center text-muted-foreground" }, "当前暂无匹配的工单记录。");
  return h("ul", { className:"space-y-1.5" }, rows.map(r=>
    h("li",{ key:r.intent, className:"sciauto-topo-tile" },
      h("div",{ className:"min-w-0 flex-1" },
        h("strong",{ className:"block truncate text-foreground" }, (r.seq ? "#" + r.seq + " " : "") + r.title),
        h("span",{ className:"text-[11px] text-muted-foreground" },TICKET_STATUS_LABELS[r.status],r.unread && " · 未读")),
      r.id ? ticketAction("查看会话",() => navigateTickets(ctx,r),ctx.busy) :
        ctx.writable && ticketAction("重试投递",() => writeTicket(ctx,()=>deliverTicket(ctx,r.intent)),ctx.busy))));
}

function navigateTickets(ctx,target,refresh = false) {
  if (ctx.guard.locked || !ctx.current(ctx.serial)) return;
  if (refresh) loadOptions(ctx);
  ctx.update(refresh ? { error:"" } : { composing:false, error:"", notice:"" });
  readTickets(ctx,target,refresh ? ctx.expected : null);
}

function TicketControls({ ctx }) {
  return h("div",{ className:"flex flex-wrap items-center gap-1.5" },
    ctx.target ? ticketAction("返回列表",() => navigateTickets(ctx,null),ctx.busy,"ghost") :
      h(StudioSelect, { "aria-label":"工单状态筛选", value:ctx.filter, className:"text-xs",
        onChange:e=>ctx.update({filter:e.target.value}) },
        h("option",{value:"all"},"全部状态"),
        Object.entries(TICKET_STATUS_LABELS).map(([id,label])=>h("option",{key:id,value:id},label))),
    ticketAction("刷新",()=>navigateTickets(ctx,ctx.target,true),ctx.busy),
    !ctx.target && ctx.options && h(Button,{size:"sm",variant:ctx.composing?"secondary":"default",
      className:"rounded-full gap-1",disabled:ctx.busy,onClick:()=>ctx.update({composing:!ctx.composing,error:""})},
      h(ctx.composing?CloseXSvg:PlusSvg,{className:"size-3"}),ctx.composing?"收起":"新建工单"));
}

function TicketDesk(props) {
  const ctx = useTickets(props);
  const error = [ctx.optionsError,ctx.loadError,ctx.error].filter(Boolean).join(" · ");
  return h(React.Fragment, null,
    h(TicketControls,{ctx}),
    ctx.notice && h("p",{role:"status"},ctx.notice),
    error && h("p",{role:"alert",className:"rounded-lg px-2.5 py-1.5 sciauto-banner-error"},error),
    ctx.composing && ctx.options && h(TicketEditor,{ctx}),
    ctx.loading && h("p",{role:"status"},"正在读取工单…"),
    !ctx.loading && ctx.rows && (ctx.row ? h(TicketThread,{ctx}) : h(TicketList,{ctx})));
}

function TicketProjectPicker({ projects, pid, choose }) {
  return projects.length > 0 && h(StudioSelect,{ "aria-label":"选择工单所属工程",value:pid || "",
      className:"text-xs",onChange:e=>choose(e.target.value) },
      h("option",{value:""},"选择项目…"), projects.map(p=>h("option",{key:p.id,value:p.id},p.title)));
}

export function OpenTicketsPanel({ project, projects = [], request, writable = false }) {
  const [chosen, choose] = React.useState("");
  const owner = project?.id ? project : projects.find(p => p.id === chosen);
  const pid = owner?.id, canWrite = writable && owner?.role !== "reader";
  return h("section",{ "data-open-tickets-panel":"true",className:"sciauto-rail-card space-y-3 text-xs" },
    h("strong",{className:"text-sm font-semibold text-foreground"},"科研工单与技术反馈"),
    !project?.id && h(TicketProjectPicker,{ projects, pid, choose }),
    pid ? h(TicketDesk,{key:pid,pid,request,writable:canWrite}) :
      h("p",{role:"status"},"请先选择工单所属工程。"));
}

const LAB_RESOURCE_CATEGORIES = [
  {
    id: "cryoem-bio",
    title: "结构生物与冷冻电镜",
    Icon: AtomSvg,
    items: [
      { name: "MRC / CCP4 / NIfTI 体数据解析", tag: "内置引擎", prompt: "请检查工程内冷冻电镜 .mrc 密度图体素间距、统计分布并生成正交切片对比。" },
      { name: "PDB / mmCIF / SDF 分子结构分析", tag: "三维构象", prompt: "请解析工程内分子结构文件的活性口袋残基距离与配体配位几何。" },
      { name: "FASTA 多序列比对与进化树", tag: "序列演化", prompt: "请对工程内序列文件执行多序列保守位点统计并构建系统发育分析报告。" },
    ],
  },
  {
    id: "comp-sci",
    title: "科学计算与统计建模",
    Icon: DatabaseSvg,
    items: [
      { name: "NumPy / SciPy / HDF5 张量计算", tag: "沙箱内核", prompt: "请在隔离科学沙箱中加载工程高维数组，核查非有限值并输出可复现统计检验。" },
      { name: "SPSS .sav 数据字典与可逆清洗", tag: "审计台账", prompt: "请核查工程内调查或临床数据集的变量缺失码并建立可逐步回放的清洗流水线。" },
      { name: "R / Python 双栈混合效应回归", tag: "显著性核验", prompt: "请构建带 95% 置信区间与效应量的回归模型，并生成出版级矢量对比图。" },
    ],
  },
  {
    id: "mesh-pub",
    title: "三维几何与学术出版",
    Icon: CubeSvg,
    items: [
      { name: "PLY / STL / OBJ / VTK 网格测量", tag: "几何拓扑", prompt: "请计算工程内三维网格模型的闭合表面积、包围盒尺寸与顶点质量分布。" },
      { name: "Typst / XeLaTeX 文稿编译", tag: "在线 PDF", prompt: "请将当前实验结论整理为符合期刊三线表规范的学术手稿并编译核验引用标签。" },
      { name: "OpenAlex / PubMed / arXiv 检索", tag: "引文保真", prompt: "请检索近五年核心对照文献，逐条核对 DOI 与原文证据后更新参考文献库。" },
    ],
  },
];

export function LabResourceCatalogPanel({ onInsertPrompt }) {
  const [catFilter, setCatFilter] = React.useState("all");
  const visibleCats = LAB_RESOURCE_CATEGORIES.filter((c) => catFilter === "all" || c.id === catFilter);

  return h(
    "section",
    { "data-lab-resource-catalog": "true", className: "space-y-3 text-xs" },
    h(
      "div",
      { className: "flex flex-wrap items-center justify-between gap-2" },
      h(
        "div",
        { className: "flex items-center gap-2" },
        h("span", { className: "sciauto-icon-badge" }, h(BookSvg, { className: "size-3.5" })),
        h("strong", { className: "text-sm font-semibold text-foreground" }, "实验室科研软件与能力目录"),
      ),
      h(
        "div",
        { className: "sciauto-segmented" },
        [
          ["all", "全部领域"],
          ...LAB_RESOURCE_CATEGORIES.map((c) => [c.id, c.title]),
        ].map(([id, lbl]) =>
          h(
            "button",
            {
              key: id,
              type: "button",
              "data-active": String(catFilter === id),
              onClick: () => setCatFilter(id),
              className: "sciauto-segmented-btn",
            },
            lbl,
          ),
        ),
      ),
    ),
    visibleCats.map((cat) =>
      h(
        "div",
        { key: cat.id, className: "sciauto-rail-card space-y-2.5" },
        h(
          "div",
          { className: "flex items-center gap-2" },
          h(cat.Icon, { className: "size-4 text-muted-foreground" }),
          h("strong", { className: "text-foreground" }, cat.title),
        ),
        h(
          "div",
          { className: "sciauto-form-grid" },
          cat.items.map((item) =>
            h(
              "article",
              { key: item.name, className: "rounded-xl border p-2.5 space-y-2" },
              h(
                "div",
                { className: "flex items-center justify-between gap-2" },
                h("strong", { className: "text-foreground" }, item.name),
                h("span", { className: "sciauto-chip font-mono text-[10px]" }, item.tag),
              ),
              h("p", { className: "text-[11px] text-muted-foreground" }, item.prompt),
              onInsertPrompt &&
                h(
                  Button,
                  {
                    size: "sm",
                    variant: "secondary",
                    onClick: () => onInsertPrompt(item.prompt),
                    className: "rounded-full gap-1",
                  },
                  h(SendPromptSvg, { className: "size-3" }),
                  "调用此能力",
                ),
            ),
          ),
        ),
      ),
    ),
  );
}
