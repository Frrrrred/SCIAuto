// Project-backed editor. Only a matching receipt may retire the in-memory draft.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { CommentPinSvg } from "./sciauto-icons.js";
import { makeIntent } from "../api/rpc-client.js";
import { ModalDialog } from "./modal-dialog.js";
import { InlineSelectionEditBar } from "../../ui/inline-selection-edit.js";
import { PierreSplitDiffReviewer } from "../../ui/split-diff-reviewer.js";

const R = react(), h = R.createElement;
const CommentComposer = R.lazy(() => import("./sciauto-review-comments.js").then(m => ({ default:m.InlineCommentComposer })));
const digest = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
const lines = value => value.replace(/\r\n?/g, "\n");
const validText = data => typeof data?.text === "string" && digest(data.sha);
const action = (label, onClick, disabled, variant = "outline") =>
  h(Button, { type:"button", size:"sm", variant, onClick, disabled }, label);

export function verifiedSource(data, item) {
  if (!validText(data) || !item.path || (data.path != null && data.path !== item.path) ||
      !data.origin?.filekey || !digest(data.origin.stamp))
    throw Error("文件内容或版本不完整，请刷新目录后重试");
  return { text:lines(data.text), sha:data.sha, origin:data.origin, item };
}

function matchesWrite(result, body) {
  return result.id === body.intent && result.path === body.item.path &&
    result.oldsha === body.base && digest(result.newsha);
}

function accepted(result, body) {
  if (result?.status === "unchanged" && result.id === null) return "无需写入";
  if (result?.status !== "done" || !matchesWrite(result, body))
    throw Error("保存回执与本次修改不符，草稿已保留。请核对后重试。");
  return "已保存";
}

async function compare(e) {
  const { project, request, path, source, draft, update } = e;
  update({ conflict:null, checkAgain:true, diff:null });
  const data = await request("host-edit-compare", { project, path, origin:source.origin, content:draft });
  if (!validText(data) || data.item?.path !== path || data.item.directory || !digest(data.item.ticket))
    throw Error("磁盘版本回执不完整，请重新核对。");
  update({ conflict:{ ...data, text:lines(data.text) }, checkAgain:false });
}

function saveBody({ guard, source, conflict, draft, project }) {
  const { item, sha } = conflict || source;
  // Retries after a dropped response must refer to the same write, even if disk already changed.
  const previous = guard.attempt;
  if (previous?.base !== sha || previous.content !== draft || previous.item.ticket !== item.ticket)
    guard.attempt = { project, item, base:sha, content:draft, intent:makeIntent() };
  return guard.attempt;
}

async function afterSave(e,result,body) {
  let status=accepted(result,body);
  const {guard}=e;
  if(guard.live && e.version && !e.retentionChanged && result.status==="done"){
    try{await e.vault.clear(e.path,e.version);}
    catch{status+=" · 本机草稿未清除，请在文件列表核对";}
  }
  if(guard.live)e.onSaved(status);
  else if(guard.suspended && e.drafts.get(e.path)===guard.suspended)e.drafts.delete(e.path);
}

async function commit(e) {
  const { guard, request } = e;
  const body = saveBody(e);
  try {
    const result = await request("host-edit-save", body);
    await afterSave(e,result,body);
  } catch (err) {
    if (err?.code !== "file_changed" || !guard.live) throw err;
    guard.attempt = null;
    await compare(e);
  }
}

async function inspect(e) {
  const args = { path:e.path, before:e.source.text, after:e.draft };
  const diff = await e.request("lab-resources", { project:e.project, op:"r12-hunk-diff", args });
  if (diff?.path !== e.path || !Array.isArray(diff.hunks) ||
      ![diff.added, diff.removed].every(n => Number.isSafeInteger(n) && n >= 0))
    throw Error("改动统计不完整，请重试");
  e.update({ diff });
}

async function run(e, task) {
  const { guard, update } = e;
  if (!guard.live || guard.pending || guard.latest !== e || !e.writable) return;
  guard.pending = true;
  update({ busy:true, error:"", message:"", discard:false });
  try {
    await task(e);
  } catch (err) {
    update({ error:err?.message || "文件操作失败，草稿已保留" });
  } finally {
    guard.pending = false;
    update({ busy:false });
  }
}

function openDocument(source,previous) {
  const state={source,draft:source.text,revision:0,version:source.version,retainedText:source.retained?.draft};
  if (!previous) return state;
  if ("version" in previous) {
    state.retentionChanged=previous.version!==source.version;
    state.version=previous.version;
    if (!state.retentionChanged) state.retainedText=previous.retainedText;
  }
  if (previous.draft===source.text) return state;
  const replaced=previous.filekey!==source.origin.filekey;
  state.draft=previous.draft;
  if (replaced || previous.sha!==source.sha) {
    state.conflict={...source,replaced};
    state.baseline={filekey:previous.filekey,sha:previous.sha};
  } else state.message=state.retentionChanged?"已恢复本次编辑。另一窗口更改了本机草稿，保存文件时将保留该草稿。":"已恢复未保存的草稿";
  return state;
}

function keepDocument(guard) {
  const {drafts,path,source,draft,baseline,version,retainedText}=guard.latest;
  if (!drafts || guard.retired) return;
  if (draft===source.text) return drafts.delete(path);
  const identity=baseline || {filekey:source.origin.filekey,sha:source.sha};
  guard.suspended={...identity,draft,attempt:guard.attempt,version,retainedText};
  drafts.set(path,guard.suspended);
}

function documentActions(props,guard,path) {
  function finish(callback,value) {
    if (!guard.live) return;
    guard.retired=true;
    props.drafts?.delete(path);
    callback(value);
  }
  function suspend() {
    if (!guard.live || guard.pending) return;
    keepDocument(guard);
    guard.retired=true;
    props.onClose();
  }
  return {suspend,onClose:()=>finish(props.onClose),onSaved:status=>finish(props.onSaved,status)};
}

function requestClose(guard) {
  if (guard.pending) return;
  const current = guard.latest;
  if ([current.source.text,current.retainedText].includes(current.draft)) current.onClose();
  else current.update({ discard:true });
}

function useDocument(props) {
  const path=props.initial.item.path;
  const previous=props.drafts?.get(path) || props.initial.retained;
  const [state, set] = R.useState(()=>openDocument(props.initial,previous));
  const guard = R.useRef({ live:false,attempt:state.conflict?null:previous?.attempt }).current;
  const textareaRef = R.useRef(null);
  R.useLayoutEffect(() => {
    guard.live = true;
    return () => { guard.live = false;keepDocument(guard); };
  }, []);
  const update = patch => { if (guard.live) set(old => ({ ...old, ...patch })); };
  const close = R.useCallback(() => requestClose(guard), []);
  const edit = (draft, manual = false) => {
    if (!guard.latest.writable || guard.pending) return;
    update({ draft, discard:false, diff:null, message:"", error:"", revision:state.revision + Number(manual) });
  };
  const e = { ...props, ...state, ...documentActions(props,guard,path), path, guard, textareaRef, close, update, edit };
  guard.latest = e;
  return e;
}

function Conflict({ e }) {
  const { conflict:c, draft, busy, writable } = e;
  const locked = busy || !writable;
  const column = (label, value) => h("div", null,
    h("span", { className:"block text-[11px] font-medium text-muted-foreground" }, label),
    h("pre", { className:"sciauto-code-block max-h-40 whitespace-pre-wrap" }, value));
  function adopt() {
    e.update({ source:{ item:c.item, text:c.text, sha:c.sha, origin:e.source.origin }, draft:c.text,
      conflict:null, baseline:null, error:"", message:"已载入磁盘最新版本", diff:null, discard:false, revision:e.revision+1 });
  }
  return h("div", { className:"space-y-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs" },
    h("strong", { className:"block text-foreground" }, c.replaced ? "原文件已被替换，请核对磁盘版本" : "磁盘版本冲突对照"),
    h("div", { className:"sciauto-grid-2col grid grid-cols-1 gap-2" },
      column("磁盘最新版本", c.text), column("当前编辑草稿", draft)),
    h("div", { className:"flex flex-wrap justify-end gap-1.5" },
      action("采用磁盘版本", adopt, locked), action("以当前草稿覆盖保存", () => run(e,commit), locked, "default")));
}

function Diff({ e }) {
  const { diff, chatId, writable, busy } = e;
  return h("div", { className:"space-y-1.5 rounded-xl border bg-muted/30 p-2.5 text-xs" },
    h("div", { className:"flex items-center justify-between" },
      h("strong", null, `改动统计 · 新增 +${diff.added} 行 / 删除 -${diff.removed} 行（${diff.hunks.length} 个差异块）`),
      action("收起", () => e.update({ diff:null }), false, "ghost")),
    h(PierreSplitDiffReviewer, { key:chatId, project:e.project, chat:chatId, filePath:e.path,
      hunks:diff.hunks, writable:writable && !busy && !!chatId, request:e.request }));
}

async function keepSnapshot(e) {
  const version=await e.vault.keep(e.source,e.draft,e.version);
  e.update({version,retainedText:e.draft,message:"已在本机加密保留当前草稿，后续修改需再次保留。"});
}

async function clearSnapshot(e) {
  await e.vault.clear(e.path,e.version);
  e.update({version:"",retainedText:undefined,message:"已清除本机草稿，当前编辑内容未变。"});
}

function RetentionControls({e,locked}) {
  if(!e.vault?.rows || [e.conflict,e.checkAgain,e.retentionChanged].some(Boolean))return null;
  if(e.version && e.draft===e.retainedText)return action("清除保留草稿",()=>run(e,clearSnapshot),locked);
  if(e.draft===e.source.text)return null;
  return action(e.version?"更新保留草稿":"保留到下次启动",()=>run(e,keepSnapshot),locked);
}

function Controls({ e }) {
  const locked = e.busy || !e.writable;
  if (e.discard) return h("div", { role:"alertdialog", "aria-label":"放弃未保存的更改", className:"flex items-center justify-end gap-2" },
    "文件尚未保存", action("继续编辑", () => e.update({ discard:false })), action(e.version?"放弃本次修改":"放弃草稿", e.onClose, e.busy, "destructive"));
  return h("div", { className:"flex flex-wrap items-center justify-end gap-2 pt-1" },
    action("取消", e.close, e.busy, "ghost"),
    e.drafts && e.draft!==e.source.text && action("稍后继续",e.suspend,e.busy),
    h(RetentionControls,{e,locked}),
    !e.conflict && (e.checkAgain ? action("重新核对磁盘", () => run(e,compare), locked)
      : action("保存修改", () => run(e,commit), locked, "default")));
}

function Header({ e }) {
  const locked = !e.writable || e.busy;
  return h("div", { className:"flex items-center gap-1" },
    action("对比改动", () => run(e,inspect), locked),
    e.chatId && h(Button, { size:"sm", variant:"ghost", disabled:locked,
      onClick:() => e.update({ comment:e.comment === e.chatId ? "" : e.chatId }) },
      h(CommentPinSvg, { className:"size-3.5" }), "加批注"));
}

function Source({ e }) {
  const disabled = e.busy || !e.writable;
  return h(R.Fragment, null,
    h(InlineSelectionEditBar, { key:e.chatId+"/"+e.revision, textareaRef:e.textareaRef, projectId:e.project,
      chatId:e.chatId, filePath:e.path, value:e.draft, writable:!disabled, request:e.request, onChangeValue:e.edit }),
    h("textarea", { "aria-label":"编辑工程文件源码", rows:16, ref:e.textareaRef, value:e.draft,
      readOnly:!e.writable, disabled:!!e.busy, onChange:event => e.edit(event.target.value,true),
      className:"w-full font-mono text-xs leading-relaxed" }));
}

function Comments({ e }) {
  if (!R.Suspense || !e.writable || !e.chatId || e.comment !== e.chatId) return null;
  return h(R.Suspense, { fallback:null }, h(CommentComposer, { key:e.chatId, project:e.project, chat:e.chatId,
    targetPath:e.path, modality:/\.(tex|typ)$/i.test(e.path) ? "manuscript_tex" : "code_hunk",
    quote:e.draft.slice(0,120), request:e.request, onCancel:() => e.update({ comment:"" }),
    onSaved:() => e.update({ comment:"", message:"已加入本会话审阅返工篮" }) }));
}

export function OnlineFileEditorModal(props) {
  const e = useDocument(props);
  return h(ModalDialog, { open:true, title:"编辑 · "+e.path, maxWidth:"52rem",
    dataAttr:"data-file-editor-modal", headerExtra:h(Header,{e}), onClose:e.close },
    h("div", { className:"space-y-2.5" },
      !e.writable && h("p", { role:"status" }, "当前只读，草稿已保留，可复制后关闭。"),
      e.error && h("p", { role:"alert", className:"sciauto-banner-error rounded-lg px-3 py-1.5 text-xs" }, e.error),
      e.message && h("p", { role:"status", className:"sciauto-banner-ok rounded-lg px-3 py-1.5 text-xs" }, e.message),
      e.conflict && h(Conflict,{e}), h(Source,{e}),
      e.diff && h(Diff,{e}), h(Comments,{e}), h(Controls,{e})));
}
