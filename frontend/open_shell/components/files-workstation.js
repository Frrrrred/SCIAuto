// Clean-room MIT Project Files Workstation, Conflict-Checked Source Editor, CAS Rewind & Review Comments.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import {
  FolderSvg,
  EditPenSvg,
  DownloadSvg,
  SparklesSvg,
  ExternalSvg,
  PlusSvg,
  TrashSvg,
  AttachPaperclipSvg,
  CopyCloneSvg,
  AttachmentFormatIcon,
} from "./sciauto-icons.js";
import { DownloadPanel, useProjectDownloads } from "./project-downloads.js";
import { initializeResearchFiles, readFileAsBase64 } from "../api/rpc-client.js";
import { openProjectFolder } from "../api/workbench-loader.js";
import { OnlineFileEditorModal, verifiedSource } from "./online-file-editor.js";
import { RetainedDrafts, useDraftStorage } from "./editor-draft-storage.js";
import { EmptyStateGraphic } from "../components/visual-graphics.js";
import { isScientificPreviewFile, ScientificFileViewer } from "../components/science-viewers-open.js";
import { OpenGitPanel } from "../components/git-and-tickets-open.js";
import { TimeTravelDrawer } from "../../ui/checkpoint-history.js";

const React = react(),
  h = React.createElement;

const LazyReviewCommentsTray = React.lazy(() => import("./sciauto-review-comments.js").then((m) => ({ default: m.ReviewCommentsTray })));

const isDirectory = item => item.directory || item.kind === "directory" || item.isDir;
const join = (parent, name) => parent ? parent+"/"+name : name;

function folderFor({ bundle, cwd }) {
  const folder = bundle.folder;
  if (!folder?.directory || folder.path !== cwd || !folder.ticket) throw Error("目录信息已失效，请重新载入目录");
  return folder;
}

async function trashMember({ request, pid:project }, item) {
  const r = await request("delete-member", { project, item });
  if (r?.path !== item.path || !/^deleted-[a-f0-9]{32}$/.test(r.receipt))
    throw Error("回收站回执不符，请刷新目录后核对");
  return "已移入工程回收站 · " + item.name;
}

async function renameMember({ request, pid:project }, folder, item, name) {
  const r = await request("rename-member", { project, folder, item, name });
  if (r?.path !== join(folder.path,name) || r.name !== name || !r.ticket || r.directory !== item.directory)
    throw Error("重命名回执不符，请刷新目录后核对");
  return "已重命名为 " + name;
}

async function submitMember(s) {
  const { form, request, pid:project } = s;
  const { item, kind, text } = form;
  if (kind === "delete") return trashMember(s,item);
  const name = form.name.trim(), folder = folderFor(s);
  if (!name) throw Error("请输入名称");
  if (kind === "rename") return renameMember(s,folder,item,name);
  const r = await request("create-member", { project, folder, name, kind, text });
  if (r?.name !== name || r.kind !== kind || r.size !== new TextEncoder().encode(text).byteLength)
    throw Error("创建回执不符，请刷新目录后核对");
  return "已创建" + (kind === "directory" ? "目录 " : "文件 ") + name;
}

async function uploadMembers(s, files) {
  const folder = folderFor(s);
  let count = 0;
  for (const file of files) {
    try {
      const encoded = await readFileAsBase64(file);
      if (!s.allowed()) throw Error("当前工程不再可写");
      const r = await s.request("upload-member", { project:s.pid, folder, name:file.name, encoded });
      if (r?.name !== file.name || r.size !== file.size || !r.sha256) throw Error("上传回执不符，请刷新目录后核对");
      count++;
    } catch (err) {
      throw Error(`已上传 ${count} 个文件，${file.name} 未确认 · ${err.message}`);
    }
  }
  return `已上传 ${count} 个文件至 /${s.cwd}`;
}

function finishForm(s) {
  if (s.form.item && s.preview?.path === s.form.item.path) s.closePreview();
  s.setForm(null);
}

async function perform(s, task, files) {
  if (!s.allowed() || s.reads.locked) return;
  s.reads.locked = true;
  ++s.reads.edit;
  s.setBusy(true);
  s.setStatusBanner(null);
  try {
    const text = await task(s,files);
    if (task === submitMember) finishForm(s);
    if (s.reads.live) await s.loadDir(s.cwd,text);
  } catch (err) {
    if (task === uploadMembers) await s.loadDir(s.cwd);
    report(s,err,"工程文件操作失败");
  } finally {
    s.reads.locked = false;
    s.setBusy(false);
  }
}

function MemberForm({ state:s }) {
  const { form, setForm, busy } = s;
  const cancel = h(Button, {type:"button",size:"sm",variant:"ghost",disabled:busy,onClick:()=>setForm(null)}, "取消");
  if (form.kind === "delete") return h("div", { role:"alertdialog", "aria-label":"确认删除文件",
    className:"flex flex-wrap items-center justify-between gap-1.5 rounded-xl border border-rose-500/40 bg-rose-500/10 p-2" },
    h("span", {className:"truncate text-[11px] text-foreground"}, `移入回收站 · ${form.item.name}？`),
    h("div", {className:"flex gap-1"}, cancel,
      h(Button, {type:"button",size:"sm",variant:"destructive",disabled:busy,onClick:()=>perform(s,submitMember)}, "确认删除")));
  const rename = form.kind === "rename", folder = form.kind === "directory";
  const labels = { rename:"重命名工程成员", directory:"新目录名称", file:"新文件名称" };
  const attrs = {disabled:busy, className:"w-full text-xs"};
  return h("form", {
    onSubmit:e=>{ e.preventDefault(); perform(s,submitMember); },
    className:rename ? "flex items-center gap-1 rounded-xl border bg-background p-2" : "space-y-1.5 rounded-xl border bg-background p-2",
  },
    !rename && h("strong", {className:"block text-[11px] text-foreground"}, folder ? "新建子文件夹":"新建文本或代码文件"),
    h("input", { ...attrs, required:true, "aria-label":labels[form.kind],
      placeholder:folder?"文件夹名称（如 data_raw）":"文件名（如 notes.md 或 analysis.py）",
      value:form.name,onChange:e=>setForm({...form,name:e.target.value}) }),
    form.kind === "file" && h("textarea", { ...attrs, "aria-label":"新文件内容", rows:3, placeholder:"初始文件内容（选填）…",
      className:"w-full font-mono text-xs", value:form.text,onChange:e=>setForm({...form,text:e.target.value}) }),
    h("div", {className:"flex justify-end gap-1"}, cancel,
      h(Button, {type:"submit",size:"sm",variant:"secondary",disabled:busy}, rename ? "保存":"创建")));
}

function MemberTools({ state:s, initialize }) {
  const disabled = !!(s.editing);
  const create = (kind,label) => h(Button, { size:"sm",variant:"outline",disabled,
    onClick:()=>s.begin({kind,name:"",text:""}) }, kind==="file" && h(PlusSvg,{className:"size-3"}), label);
  function upload(ev) {
    const files = Array.from(ev.target.files || []);
    ev.target.value = "";
    if (files.length) perform(s,uploadMembers,files);
  }
  return h("div", { className:"flex flex-wrap items-center gap-1" },
    create("file","新文件"), create("directory","新目录"),
    h("label", {className:"sciauto-btn sciauto-btn-outline sciauto-btn-sm cursor-pointer"}, "上传",
      h("input",{type:"file",multiple:true,hidden:true,disabled,onChange:upload})),
    h(Button, {size:"sm",variant:"ghost",disabled,onClick:initialize}, "初始化目录"));
}

export function ProjectFilesInspector(props) {
  return h(FileWorkspace, {...props,key:props.project?.id});
}

function checkedDirectory(res, path) {
  if (res?.folder && res.folder.path !== path) throw Error("目录路径与当前选择不符");
  if (!Array.isArray(res?.items)) throw Error("目录回执不完整");
  return res;
}

function report(s, err, fallback, saved = "") {
  s.setStatusBanner({ tone:"error", text:[saved,err?.message || fallback].filter(Boolean).join(" · ") });
}

async function loadDirectory(s, path = s.cwd, saved = "") {
  const { pid:project, request, reads } = s;
  if (!reads.live || !project) return;
  if (path !== s.cwd) s.closePreview();
  ++reads.edit;
  const seq = ++reads.dir;
  // Disable old controls synchronously, including callbacks captured before the render.
  reads.loading = true;
  s.setLoading(true);
  try {
    const res = await request("members",{ project, path });
    if (seq !== reads.dir) return;
    s.setBundle(checkedDirectory(res,path));
    s.setCwd(path);
    if (s.fileView) s.fileView.path = path;
    s.setStatusBanner(saved ? { tone:"ok", text:saved } : null);
    return res;
  } catch (err) {
    if (seq === reads.dir) report(s,err,"读取工程目录失败",saved);
  } finally {
    if (seq === reads.dir) {
      reads.loading = false;
      s.setLoading(false);
    }
  }
}

function useFiles(props, chatId, subMode) {
  const [cwd,setCwd] = React.useState(props.fileView?.path || "");
  const [bundle,setBundle] = React.useState(null);
  const [preview,setPreview] = React.useState(null);
  const [form,setForm] = React.useState(null);
  const [editor,setEditor] = React.useState(null);
  const [busy,setBusy] = React.useState(false);
  const [loading,setLoading] = React.useState(false);
  const [banner,setStatusBanner] = React.useState(null);
  const reads = React.useRef({ dir:0, file:0, edit:0 }).current;
  const s = { ...props, pid:props.project?.id, chatId, subMode, reads, cwd, setCwd, bundle, setBundle, preview, setPreview,
    form, setForm, editor, setEditor, busy, setBusy, loading, setLoading, banner, setStatusBanner, editing:!!(busy || loading || form || editor),
    loadDir:(...args) => loadDirectory(s,...args), closePreview:() => { ++reads.file; setPreview(null); },
    allowed:() => canWrite(s), begin:next => { if (canWrite(s) && !reads.locked) setForm(next); } };
  reads.owner = s;
  React.useLayoutEffect(() => {
    reads.live = true;
    return () => { reads.live = false; ++reads.dir; ++reads.file; };
  }, []);
  React.useLayoutEffect(() => {
    ++reads.edit;
    return () => { ++reads.edit; };
  }, [s.pid, s.writable, subMode, chatId, !!form]);
  React.useEffect(() => {
    if (subMode === "files" && props.request) s.loadDir(cwd);
  }, [s.pid, subMode]);
  return s;
}

function canWrite(s) {
  const { live, loading, owner } = s.reads;
  return !!(live && !loading && s.pid && owner.writable && owner.subMode === "files" &&
    owner.form === s.form && owner.cwd === s.cwd && !owner.editor);
}

function afterRestore(s, result) {
  const { reads, chatId } = s;
  const now = reads.owner;
  if (!reads.live || now.chatId !== chatId) return;
  if (result.mode !== "chat_only") {
    ++reads.dir;
    ++reads.edit;
    reads.loading = false;
    s.setLoading(false);
    s.closePreview();
    s.setForm(null);
    s.setBundle(null);
    if (now.subMode === "files") now.loadDir();
  }
  return now.onRewound?.(result);
}

async function inspectItem(s, item) {
  if (!s.pid || !s.request || s.reads.loading) return;
  const path = item.path || join(s.cwd,item.name);
  if (isDirectory(item)) {
    if (!s.editing) return s.loadDir(path);
    return;
  }
  return previewFile(s,item,path);
}

async function previewFile(s,item,path) {
  const { pid:project, request, reads } = s;
  const seq = ++reads.file;
  const view = { item:{...item,path}, name:item.name, path };
  if (isScientificPreviewFile(item.name)) return s.setPreview({ ...view, kind:"science" });
  try {
    const res = await request("host-file", { project, item });
    if (typeof res?.text !== "string") throw Error("预览回执缺少文件内容");
    if (seq === reads.file) s.setPreview({ ...view, kind:"text", text:res.text });
  } catch (err) {
    if (seq === reads.file) report(s,err,"预览文件失败（二进制文件可直接点击下载）");
  }
}

const editorLocked=s=>s.editing || s.vault?.loading;

async function loadSource(s,item,seq) {
  const data=await s.request("host-edit-source", { project:s.pid, item });
  if (seq !== s.reads.edit) return;
  const source=verifiedSource(data,item);
  const version=s.vault?.rows?.get(item.path) || "";
  if (version && !s.drafts.has(item.path)) source.retained=await s.vault.read(item.path);
  return {...source,version};
}

async function openEditor(s,item) {
  if (editorLocked(s) || !s.request || !s.allowed()) return;
  const seq = ++s.reads.edit;
  s.setStatusBanner(null);
  try {
    const source=await loadSource(s,item,seq);
    if (seq === s.reads.edit) s.setEditor(source);
  } catch (err) {
    if (seq === s.reads.edit) report(s,err,"打开在线源码编辑器失败");
  }
}

async function refreshSaved(s, item, notice) {
  const seq = ++s.reads.file;
  const res = await s.loadDir(s.cwd, notice);
  if (seq !== s.reads.file) return;
  if (!res) {
    s.setStatusBanner(old => old && ({...old, retry:() => refreshSaved(s,item,notice)}));
    return;
  }
  if (s.preview?.path !== item.path) return;
  const current = res.items.find(row => row.path === item.path);
  if (current) await inspectItem(s.reads.owner,current);
}

function saved(s,status) {
  const { item } = s.editor;
  const notice = status + " · " + item.name;
  s.setEditor(null);
  s.setStatusBanner({ tone:"ok", text:notice });
  if (s.preview?.path === item.path) s.setPreview(null);
  refreshSaved(s,item,notice);
}

function download(s,item) {
  if (s.reads.live) s.downloads.enqueue(item);
}

async function attach(s,item) {
  try {
    const ref = await s.request("select-member", { project:s.pid, item });
    if (!s.reads.live || s.chatId !== s.reads.owner.chatId) return;
    if (ref?.path !== item.path || ref.ticket !== item.ticket || !/^[a-f0-9]{64}$/.test(ref.stamp))
      throw Error("引用回执与所选文件不符，请重新选择");
    s.onAttachMember({ name:item.name, ref, folder:s.bundle.folder });
  } catch (err) {
    report(s,err,"引用文件失败");
  }
}

const smallButton = (text,onClick,disabled=false,variant="ghost",icon) =>
  h(Button, {size:"sm",variant,disabled,onClick}, icon && h(icon,{className:"size-3"}), text);

function iconButton(label,title,icon,onClick,disabled=false,extra="") {
  return h("button",{ type:"button", "aria-label":label, title, onClick, disabled, className:"sciauto-icon-action"+extra },
    h(icon,{className:"size-3"}));
}

function editAction(s,item) {
  const disabled=editorLocked(s),onClick=()=>openEditor(s,item);
  return s.drafts.has(item.path) || s.vault?.rows?.has(item.path)
    ? h(Button,{type:"button",size:"sm",variant:"outline","aria-label":"继续编辑 "+item.name,
        disabled,onClick},"继续编辑")
    : iconButton("在线编辑 "+item.name,"在线源码编辑（带冲突校验）",EditPenSvg,onClick,disabled);
}

function FileActions({s,item}) {
  const { name } = item;
  return h(React.Fragment,null,
    s.writable && editAction(s,item),
    iconButton("下载 "+name,"下载原文件",DownloadSvg,()=>download(s,item)),
    s.onOpenFileSideChat && iconButton("围绕 "+name+" 旁路快问","挂载此文件打开旁路快问 (/btw)",SparklesSvg,
      ()=>s.onOpenFileSideChat(item.path || join(s.cwd,name)),false," text-sky-500"),
    s.onAttachMember && iconButton("引用 "+name+" 到对话输入","引用到对话输入",AttachPaperclipSvg,()=>attach(s,item)));
}

function MemberRow({ s, item }) {
  const folder = isDirectory(item), {name} = item;
  return h("li", {className:"rounded-lg border bg-background/80 px-2 py-1.5 space-y-1"},
    h("div", {className:"flex items-center justify-between gap-1.5"},
      h("button", { type:"button", disabled:!!(folder && s.editing) || s.reads.loading, onClick:()=>inspectItem(s,item),
        className:"inline-flex min-w-0 flex-1 items-center gap-1.5 truncate text-left font-mono text-[11px] text-foreground hover:underline cursor-pointer",
        style:{ background:"transparent", border:"none", padding:0 }},
        folder ? h(FolderSvg,{className:"size-3.5 shrink-0 text-amber-500"})
          : h(AttachmentFormatIcon,{name,className:"size-3.5 shrink-0 text-muted-foreground"}),
        h("span",{className:"truncate"},name)),
      h("div",{className:"flex items-center gap-0.5 shrink-0"},
        !folder && h(FileActions,{s,item}),
        s.writable && iconButton("重命名 "+name,"重命名",CopyCloneSvg,()=>s.begin({kind:"rename",item,name}),s.editing),
        s.writable && iconButton("删除 "+name,"删除",TrashSvg,()=>s.begin({kind:"delete",item}),s.editing," sciauto-icon-action-danger"))));
}

function Preview({s}) {
  const {preview:p, onOpenFileSideChat:ask} = s;
  return h("div", {className:"space-y-1.5 border-t pt-2"},
    h("div", {className:"flex items-center justify-between gap-1"},
      h("strong",{className:"truncate font-mono text-[11px]"},p.name),
      h("div",{className:"flex items-center gap-1"},
        s.writable && smallButton("编辑",()=>openEditor(s,p.item),editorLocked(s),"outline",EditPenSvg),
        smallButton("下载",()=>download(s,p.item),false,"ghost",DownloadSvg),
        ask && smallButton("快问",()=>ask(p.path),false,"ghost",SparklesSvg),
        smallButton("关闭",s.closePreview))),
    p.kind === "science" ? h(ScientificFileViewer,{project:s.pid,file:p.item,request:s.request})
      : h("pre",{className:"sciauto-code-block max-h-48 whitespace-pre-wrap"},p.text));
}

function MemberList({s}) {
  const {items} = s.bundle;
  if (items.length) return h("ul",{className:"max-h-56 space-y-1 overflow-y-auto pr-0.5"},
    items.map(item=>h(MemberRow,{key:item.name,s,item})));
  return h(EmptyStateGraphic, {kind:"files", title:"暂无文件"});
}

function DirectoryAccess({s}) {
  if (!s.pid) return h("p",null,"请先选择项目。");
  if (!s.request) return h("p",{role:"alert"},"项目文件服务未连接。");
  if (s.loading || !s.banner) return h("p",{role:"status"},"正在读取目录 /"+s.cwd+"…");
  return h("div",{className:"flex flex-wrap items-center gap-1"},
    smallButton("重试",()=>s.loadDir(),false,"outline"),
    s.cwd && smallButton("返回根目录",()=>s.loadDir("")));
}

function Files({s}) {
  const {cwd,writable} = s;
  if (!s.bundle) return h(DirectoryAccess,{s});
  const initialize = () => perform(s, v=>initializeResearchFiles(v.request,v.pid,v.project.title));
  return h(React.Fragment,null,
    h("div",{className:"flex flex-wrap items-center justify-between gap-1"},
      h("span",{className:"inline-flex min-w-0 items-center gap-1 font-semibold text-foreground"},
        h(FolderSvg,{className:"size-3.5 shrink-0 text-muted-foreground"}),
        h("span",{className:"truncate font-mono text-[11px]"},cwd ? "/"+cwd : "/ (根目录)")),
      cwd && smallButton("上一级",()=>s.loadDir(cwd.split("/").slice(0,-1).join("/")),s.editing)),
    writable && h(MemberTools,{state:s,initialize}),
    writable && s.form && h(MemberForm,{state:s}),
    h(MemberList,{s}),
    s.preview && h(Preview,{s}));
}

function Comments({s}) {
  if (!s.chatId) return h("p",{className:"text-[11px] text-muted-foreground"},"请先选择对话。");
  if (!React.Suspense) return null;
  return h(React.Suspense,{fallback:h("p",{className:"text-[11px] text-muted-foreground"},"正在加载批注篮…")},
    h(LazyReviewCommentsTray,{project:s.pid || "", chat:s.chatId, request:s.request, writable:s.writable, onInsertPrompt:s.onInsertPrompt}));
}

function Panel({s,target}) {
  const {project,session,request,writable,chatId} = s;
  switch (s.subMode) {
    case "git": return h(OpenGitPanel,{project,session,writable,request});
    case "rewind": {
      const restored = result => afterRestore(s,result);
      return h(TimeTravelDrawer,{project:s.pid, chat:chatId, canSave:writable, request,
        target:target?.chat === chatId ? target : null, onDetached:restored, filesBusy:s.editing, onRewound:restored});
    }
    case "comments": return h(Comments,{s});
    default: return h(Files,{s});
  }
}

const tabs = [["files","文件"],["git","Git"],["rewind","历史快照"],["comments","批注"]];
function FileTabs({s,show}) {
  return h("div",{className:"flex items-center justify-between gap-1.5"},
    h("div",{role:"tablist","aria-label":"文件与版本工作站视图",className:"sciauto-segmented"},
      tabs.map(([id,label])=>h("button",{key:id,type:"button",role:"tab","aria-selected":s.subMode===id,
        "data-active":String(s.subMode===id),onClick:()=>show({tab:id}),className:"sciauto-segmented-btn"},label))),
    s.pid && h(Button,{size:"icon-sm", variant:"ghost", "aria-label":"在操作系统文件管理器中打开课题目录",
      title:"打开宿主机课题文件夹",onClick:async()=>s.setStatusBanner(await openProjectFolder(s.request,s.pid))},
      h(ExternalSvg,{className:"size-3.5"})));
}

function FileNotice({banner}) {
  const error = banner.tone === "error";
  return h("p",{role:error?"alert":"status",className:"rounded-lg px-2.5 py-1 text-[11px] "+(error?"sciauto-banner-error":"sciauto-banner-ok")},
    banner.text, banner.retry && smallButton("重新刷新",banner.retry));
}

function useView({project,rewindTarget:t,onRewindHandled},chatId) {
  const target = t && t.project === project?.id && t.chat === chatId && t;
  const [view,show] = React.useState(() => target ? {tab:"rewind",target} : {tab:"files"});
  React.useLayoutEffect(() => {
    if (!target) return;
    show({tab:"rewind",target});
    onRewindHandled?.(target);
  },[target]);
  return [view,show];
}

function useEditorDrafts(editorView,project,chatId) {
  const scope=JSON.stringify([project?.id,chatId,project?.role]);
  const drafts=React.useMemo(()=>editorView?.scope===scope ? editorView.drafts : new Map(),[editorView,scope]);
  React.useLayoutEffect(()=>{
    if(editorView && chatId && project?.id)Object.assign(editorView,{scope,drafts});
  },[editorView,drafts]);
  return {scope,drafts};
}

function FileWorkspace({writable=true,editorView,...props}) {
  const chatId = props.session?.id || "";
  const [view,show] = useView(props,chatId);
  const downloads = useProjectDownloads(props.project?.id,props.request,props.downloads);
  const {scope,drafts}=useEditorDrafts(editorView,props.project,chatId);
  return h(SessionFiles,{...props,key:scope,chatId,view,show,writable,downloads,drafts,canRetain:!!editorView});
}

function SessionFiles({chatId,view,show,...props}) {
  const {writable,downloads,drafts}=props;
  const s = useFiles(props,chatId,view.tab);
  s.vault=useDraftStorage(s);
  return h("article",{"data-rail-card":"files",className:"sciauto-rail-card space-y-2.5 text-xs"},
    h(FileTabs,{s,show}), s.banner && h(FileNotice,{banner:s.banner}),
    s.pid && s.subMode==="files" && !s.hideDownloads && h(DownloadPanel,{queue:downloads}),
    s.subMode==="files" && h(RetainedDrafts,{vault:s.vault,disabled:s.editing}),
    h(Panel,{s,target:view.target}),
    s.editor && h(OnlineFileEditorModal,{
      key:s.editor.item.path, initial:s.editor, project:s.pid, chatId, writable, drafts, request:s.request, vault:s.vault,
      onClose:()=>s.setEditor(null), onSaved:status=>saved(s,status),
    }));
}
