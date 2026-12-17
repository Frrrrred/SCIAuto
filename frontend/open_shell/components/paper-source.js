import { n as react } from "./sciauto-jsx-runtime.js";
import { makeIntent } from "../api/rpc-client.js";
import { refreshMemberAfterSave } from "../workspaces/images-workspace.js";

const React = react();

function listOptions(items, folder) {
  if (!Array.isArray(items)) throw Error("无法读取工程目录");
  const result = [];
  for (const member of items) {
    const path = member.path || (folder ? folder + "/" : "") + member.name;
    if (member.directory || member.isDir || member.kind === "directory") {
      result.push({path, directory:true});
    } else if (/\.(tex|typ|bib)$/i.test(path)) {
      result.push({...member,path});
    }
  }
  return result;
}

// Browse one level at a time. Opening the studio must not walk a whole project.
export function usePaperDirectory(project, request) {
  const [folder, open] = React.useState("");
  const [index, setIndex] = React.useState({items:[]});
  const [generation, refresh] = React.useState(0);
  React.useEffect(() => {
    if (!project || !request) return;
    const controller = new AbortController();
    const {signal} = controller;
    setIndex({items:[]});
    async function read() {
      try {
        const result = await request("members", {project,path:folder}, signal);
        if (!signal.aborted) setIndex({items:listOptions(result?.items,folder)});
      } catch (err) {
        if (!signal.aborted) setIndex({items:[],problem:err.message});
      }
    }
    read();
    return () => controller.abort();
  }, [project,folder,generation,request]);
  function update(item) {
    setIndex(prev=>({...prev,items:prev.items.map(m=>m.path===item.path ? item : m)}));
  }
  return {...index,folder,open,update,retry:()=>refresh(n=>n+1)};
}

function checkedDraft(state) {
  if (!Number.isSafeInteger(state?.rev) || state.rev < 0 || typeof state.source !== "string")
    throw Error("读取到的文稿内容或版本无效");
  return {source:state.source, rev:state.rev, workspace:state.workspace,workspaceDirty:state.workspaceDirty};
}

export async function readPaper(scope, item, scratch, request, signal) {
  if (scratch) return scratch;
  if (item) {
    if (item.restore) {
      // Restore the path, never a previously issued file ticket.
      item = await refreshMemberAfterSave(scope.project,item,(op,args)=>request(op,args,signal));
      signal.throwIfAborted();
      if (item.restore) throw Error("未找到原工程文件，请确认路径后重新读取");
    }
    const loaded = await request("host-edit-source", {project:scope.project,item}, signal);
    if (typeof loaded?.text !== "string" || typeof loaded.sha !== "string" || !loaded.sha ||
        (loaded.path != null && loaded.path !== item.path))
      throw Error("读取工程文件失败，无法确认内容与版本");
    return {item,sha:loaded.sha,source:loaded.text,filekey:loaded.origin?.filekey};
  }
  const state = await request("research-desk", scope, signal);
  const bib = scope.kind === "tex" && state?.bibtex ? checkedDraft(state.bibtex) : null;
  return {...checkedDraft(state),bib};
}

function identity(doc) {
  return JSON.stringify([Boolean(doc.workspace),doc.workspace?.path,doc.workspace?.filekey,doc.filekey]);
}

function version(doc) {
  return JSON.stringify([doc.rev,doc.sha,doc.workspace?.sha]);
}

function changed(field, doc) {
  if (!field) return false;
  if (!doc || field.identity !== identity(doc)) return true;
  // A save may have reached the host after the original editor closed.
  return field.text !== doc.source && (field.version !== version(doc) || field.original !== doc.source);
}

export function recoverPaper(doc, draft) {
  const {source,library} = draft ?? {};
  return {doc,text:source?.text ?? doc.source,bib:library?.text ?? doc.bib?.source ?? "",
    sourceConflict:changed(source,doc),libraryConflict:changed(library,doc.bib)};
}

function keepField(text, doc, pending=false) {
  if (!doc || (!pending && text===doc.source)) return;
  // A local revert can match a stale read while an earlier write is still in flight.
  const wait = pending && text===doc.source ? doc.tail : null;
  return {text,original:doc.source,version:version(doc),identity:identity(doc),wait};
}

export function rememberPaper(state, previous) {
  const {doc,text,bib,pending}=state;
  const source = state.sourceConflict ? previous.source : keepField(text,doc,pending>0 && previous?.source);
  const library = state.libraryConflict ? previous.library : keepField(bib,doc.bib);
  return source || library ? {source,library} : null;
}

function bound(state, source) {
  return state.workspace ? {source,workspace:state.workspace} : source;
}

function confirmVersion(state, saved, source, bibliography) {
  const rev = saved?.rev;
  if (!Number.isSafeInteger(rev) || rev < state.rev || rev > state.rev+1 ||
      (rev === 0 && !bibliography) || (bibliography && saved.source !== source))
    throw Error("未确认保存版本，请重新读取后核对");
  if (identity(state)!==identity(saved) ||
      ["sha","stamp"].some(field=>state.workspace?.[field] && !saved.workspace?.[field]))
    throw Error("保存回执与绑定的工程文件不符");
  if (rev===state.rev && source!==state.source && !(state.workspaceDirty && saved.workspace))
    throw Error("未确认新草稿版本，请重新核对");
  Object.assign(state,{rev,source,workspace:saved.workspace,workspaceDirty:false});
}

export async function saveLibrary(bib, source, {project,chat}, send) {
  const saved = await send("bib-save",{project,chat,base:bib.rev,source:bound(bib,source)});
  confirmVersion(bib,saved,source,true);
}

// A pending autosave owns the current base. Start the next write only after
// confirming its predecessor, even if the corresponding PDF job was cancelled.
export function saveDraft(doc, source, scope, send, automatic, signal) {
  async function write() {
    // Cancel queued writes on unmount. Once dispatched the host may commit even
    // if fetch aborts, so let the receipt settle before a reverted buffer reloads.
    signal.throwIfAborted();
    const saved = await send(automatic ? "save-auto-draft" : "save-draft",
      {...scope,base:doc.rev,content:bound(doc,source)});
    confirmVersion(doc,saved,source,false);
    return doc.rev;
  }
  const task = (doc.tail || Promise.resolve()).then(write);
  doc.tail = task.then(()=>{},()=>{});
  return task;
}

export async function saveFile(doc, source, project, send, update) {
  const {item,sha} = doc;
  const saved = await send("host-edit-save",{project,item,base:sha,content:source,intent:makeIntent()});
  if (saved?.status === "unchanged" && saved.id === null) {
    doc.source = source;
    return;
  }
  if (saved?.status !== "done" || saved.path !== item.path || saved.oldsha !== sha ||
      typeof saved.newsha !== "string" || !saved.newsha)
    throw Error("工程文件保存回执与当前版本不符");
  Object.assign(doc,{sha:saved.newsha,source});
  doc.item = await refreshMemberAfterSave(project,item,send);
  update(doc.item);
}

export async function compilePaper(scope, source, rev, send) {
  if (rev != null) {
    const output = await send("compile-draft",{...scope,rev});
    if (output?.rev != null && output.rev !== rev) throw Error("PDF 与当前文稿版本不符");
    return output;
  }
  const bytes = new TextEncoder().encode(source);
  const hash = await crypto.subtle.digest("SHA-256",bytes);
  const sha = Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("");
  const output = await send("preview-manuscript",{...scope,content:source});
  if (output?.sourceSha256 !== sha || output.kind !== scope.kind)
    throw Error("预览回执与当前源码不符，请重试");
  return output;
}
