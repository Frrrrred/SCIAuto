import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { DownloadSvg } from "./sciauto-icons.js";
import { triggerBlobDownload } from "../api/rpc-client.js";

const React=react(), h=React.createElement;
const active=row=>row.status==="waiting" || row.status==="running";
const finished=row=>row.status==="saved" || row.status==="browser";
const labels={waiting:"排队中",running:"正在下载",failed:"下载失败",saved:"已保存",browser:"已交给浏览器"};
const filters={all:"全部",active:"进行中",failed:"失败",done:"已处理"};
const match=(row,filter)=>filter==="all" || (filter==="active" ? active(row) : filter==="done" ? finished(row) : row.status===filter);

function recentRows(rows) {
  let history=0;
  return rows.slice().reverse().filter(r=>active(r) || ++history<=20).reverse();
}

function fileBody(file) {
  if (file?.blob instanceof Blob) return file.blob;
  if (typeof file?.base64!=="string" || !file.base64) throw Error("下载回执不完整");
  return new Blob([Uint8Array.from(atob(file.base64),c=>c.charCodeAt(0))],{type:file.mime});
}

function destination(result) {
  if (result?.path===null || (typeof result?.path==="string" && result.path && result.version)) return result;
  throw Error("下载目录信息不完整，请重新选择");
}

function savedLocation(saved,folder,size) {
  const leaf=saved?.name;
  if (typeof leaf!=="string" || !leaf || /[\\/:<>"|?*\x00-\x1f]|[. ]$/.test(leaf) || saved.size!==size)
    throw Error("未能核实保存结果，请先检查下载目录");
  return {status:"saved",name:leaf,location:folder.path.replace(/[\\/]+$/,"")+"\\"+leaf};
}

async function deliver(request,signal,file,fallback,folder) {
  const blob=fileBody(file), name=file.name || fallback;
  if (!folder?.path) {
    if (!triggerBlobDownload(name,blob)) throw Error("无法交给浏览器下载");
    return {status:"browser",name};
  }
  const saved=await request("save-download",{name,blob,version:folder.version},signal);
  return savedLocation(saved,folder,blob.size);
}

// A directory chosen in another window must not silently redirect an existing batch.
async function verifiedFolder(queue) {
  const {state,request,signal}=queue;
  if (!state.native) return null;
  const current=destination(await request("download-folder",{op:"read",version:null},signal));
  const previous=state.folder;
  queue.publish({folder:current});
  if (previous && (previous.path!==current.path || previous.version!==current.version))
    throw Error("下载目录已改变，请核对位置后重试");
  return current;
}

async function transfer(queue,row,folder) {
  const {request,project,signal}=queue;
  try {
    const file=row.item ? await request("host-download",{project,item:row.item},signal) : queue.exports.get(row.id)?.file;
    if (signal.aborted) return;
    const result=await deliver(request,signal,file,row.name,folder);
    queue.update(row,{...result,item:undefined});
  } catch (err) {
    queue.update(row,{status:"failed",error:err?.message || "请检查文件能否读取"});
  }
}

async function drain(queue) {
  if (queue.running || queue.state.choosing) return;
  queue.running=true;
  try {
    while (!queue.signal.aborted) {
      const row=queue.state.rows.find(r=>r.status==="waiting");
      if (!row) break;
      queue.update(row,{status:"running"});
      const folder=await verifiedFolder(queue);
      if (!queue.signal.aborted) await transfer(queue,row,folder);
    }
  } catch (err) {
    queue.failBatch(err?.message || "下载目录未确认，请重新选择后重试");
  } finally {
    queue.running=false;
  }
}

async function changeFolder(queue,op) {
  const {request,signal}=queue;
  const current=destination(await request("download-folder",{op:"read",version:null},signal));
  if (signal.aborted) return;
  const folder=destination(await request("download-folder",{op,version:current.version},signal));
  queue.publish({folder});
  if (op==="choose" && folder.version===current.version)
    queue.failBatch("下载目录未确认，请重新选择后重试");
}

async function configure(queue,op) {
  const {state,signal}=queue;
  if (!state.native || signal.aborted || state.choosing || queue.running) return;
  queue.publish({choosing:true,message:""});
  try {
    await changeFolder(queue,op);
  } catch (err) {
    queue.publish({message:err?.message || "无法设置下载目录"});
    queue.failBatch("下载目录未确认，请重新选择后重试");
  } finally {
    queue.publish({choosing:false});
    drain(queue);
  }
}

async function reveal(queue,row) {
  if (!row.location || !queue.state.rows.includes(row)) return;
  const seq=++queue.revealId;
  let ok=false;
  try { ok=await queue.desktop.revealPath(row.location); } catch {}
  if (seq===queue.revealId && queue.state.rows.includes(row))
    queue.publish({message:ok ? "" : "无法定位文件，请检查 "+row.location});
}

function showQueue(queue,rows) {
  queue.publish({rows,expanded:true,filter:"all",message:""});
  drain(queue);
}

function acceptsDownloads(queue) {
  return queue.project && !queue.signal.aborted;
}

function enqueue(queue,item) {
  if (!acceptsDownloads(queue) || !item?.path) return;
  const matches=r=>r.item?.path===item.path;
  const duplicate=queue.state.rows.some(r=>active(r) && matches(r));
  const rows=queue.state.rows.filter(r=>r.status!=="failed" || !matches(r));
  if (!duplicate) rows.push({id:++queue.id,item:{...item},name:item.name || item.path,status:"waiting"});
  showQueue(queue,rows);
}

// Export bytes have no safe way to be recreated by the download queue. Never retain a compiler
// or a compute callback. Release the payload on delivery, eviction, disposal or retry expiry.
function releaseExport(queue,id) {
  clearTimeout(queue.exports.get(id)?.expiry);
  queue.exports.delete(id);
}

function expireExport(queue,row) {
  const timer=setTimeout(()=>{
    if (queue.exports.get(row.id)?.expiry!==timer) return;
    releaseExport(queue,row.id);
    queue.update(row,{expired:true,error:"临时内容已释放，请回到原页面重新导出"});
  },120000);
  timer.unref?.();
  return timer;
}

function retainExports(queue,rows) {
  for (const [id,entry] of queue.exports) {
    const row=rows.find(r=>r.id===id);
    if (!row || finished(row)) releaseExport(queue,id);
    else if (row.status==="failed") entry.expiry??=expireExport(queue,row);
    else if (entry.expiry) {
      clearTimeout(entry.expiry);
      entry.expiry=null;
    }
  }
}

function enqueueExport(queue,name,data,mime) {
  if (!acceptsDownloads(queue) || !data) return false;
  const same=queue.state.rows.find(row=>row.name===name && queue.exports.get(row.id)?.data===data);
  if (same) {
    retry(queue,same.id);
    return true;
  }
  const id=++queue.id;
  const file=data instanceof Blob ? {blob:data} : {base64:data,mime};
  queue.exports.set(id,{file,data});
  const rows=[...queue.state.rows,{id,name,status:"waiting"}];
  showQueue(queue,rows);
  return true;
}

export function downloadArtifact(downloads,name,data,mime) {
  return downloads ? downloads.enqueueExport(name,data,mime) : triggerBlobDownload(name,data,mime);
}

function retry(queue,id) {
  const row=queue.state.rows.find(r=>r.id===id && r.status==="failed");
  if (!row) return;
  if (row.item) return enqueue(queue,row.item);
  if (!queue.exports.has(id)) return;
  showQueue(queue,queue.state.rows.map(r=>r===row ? {...r,status:"waiting",error:""} : r));
}

function queueStore(native,signal) {
  const listeners=new Set();
  const store={
    exports:new Map(),
    state:{rows:[],expanded:false,filter:"all",native},
    subscribe(fn){listeners.add(fn);return ()=>listeners.delete(fn);},
    publish(patch) {
      if (signal.aborted) return;
      if (patch.rows) {
        patch.rows=recentRows(patch.rows);
        retainExports(store,patch.rows);
      }
      store.state={...store.state,...patch};
      listeners.forEach(fn=>fn());
    },
    update(row,patch) {
      store.publish({rows:store.state.rows.map(r=>r.id===row.id ? {...r,...patch} : r)});
    },
    failBatch(error) {
      store.publish({rows:store.state.rows.map(r=>active(r) ? {...r,status:"failed",error} : r)});
    },
  };
  signal.addEventListener("abort",()=>{
    listeners.clear();
    store.state.rows=[];
    retainExports(store,[]);
  },{once:true});
  return store;
}

// Project members are reread by ticket. Finished exports are retried from their verified bytes.
export function createProjectDownloads(project,request,desktop=globalThis.window?.sciautoDesktop) {
  const controller=new AbortController(),{signal}=controller;
  const queue=queueStore(desktop?.isDesktopApp===true,signal);
  Object.assign(queue,{project,request,signal,desktop,id:0,revealId:0});
  return {
    subscribe:queue.subscribe, getSnapshot:()=>queue.state,
    enqueue:item=>enqueue(queue,item),
    enqueueExport:(name,data,mime)=>enqueueExport(queue,name,data,mime),
    configure:op=>configure(queue,op),
    reveal:row=>reveal(queue,row),
    toggle:()=>queue.publish({expanded:!queue.state.expanded}),
    filter:filter=>queue.publish({filter}),
    clear:()=>queue.publish({rows:queue.state.rows.filter(r=>!finished(r)),filter:"all",message:""}),
    dismiss:id=>queue.publish({rows:queue.state.rows.filter(r=>r.id!==id || !r.expired)}),
    retry:id=>retry(queue,id),
    dispose:()=>controller.abort(),
  };
}

export function useProjectDownloads(project,request,shared,scope,role) {
  const queue=React.useMemo(()=>shared || createProjectDownloads(project,request),[project,request,shared,scope,role]);
  React.useLayoutEffect(()=>()=>{if (!shared) queue.dispose();},[queue,shared]);
  return queue;
}

function action(text,onClick,props) {
  return h(Button,{type:"button",variant:"ghost",size:"sm",onClick,...props},text);
}

function retryAction(row,queue) {
  if (row.expired) return action("移除",()=>queue.dismiss(row.id),{"aria-label":"移除下载记录 "+row.name});
  return action("重试",()=>queue.retry(row.id),{"aria-label":"重试下载 "+row.name,
    title:row.item ? "重新读取项目文件" : "导出内容仅保留 2 分钟，重试不会重新计算"});
}

function DownloadRow({row,queue}) {
  return h("li",{className:"flex min-w-0 items-center gap-1 py-1"},
    h("div",{className:"min-w-0 flex-1"},
      h("div",{className:"truncate font-medium",title:row.location || row.item?.path || row.name},row.name),
      h("div",{className:"break-all "+(row.error?"text-destructive":"text-muted-foreground")},
        labels[row.status],row.error && " · "+row.error)),
    row.error && retryAction(row,queue),
    row.location && action("定位",()=>queue.reveal(row),{"aria-label":"定位 "+row.name}));
}

function Destination({queue,folder,choosing,count}) {
  return h("div",{className:"flex flex-wrap items-center gap-1"},
        folder && h("span",{className:"min-w-0 flex-1 truncate",title:folder.path || ""},folder.path || "浏览器默认目录"),
        action(choosing?"选择中…":"选择下载目录",()=>queue.configure("choose"),{disabled:choosing || count>0}),
        folder?.path && action("恢复默认",()=>queue.configure("reset"),{disabled:choosing || count>0}));
}

function DownloadFilters({queue,filter,rows}) {
  return h("div",{className:"flex flex-wrap items-center justify-between gap-1"},
        h("div",{className:"sciauto-segmented"},Object.entries(filters).map(([key,title])=>
          h("button",{key,type:"button",className:"sciauto-segmented-btn","data-active":String(key===filter),
            "aria-pressed":key===filter,onClick:()=>queue.filter(key)},title))),
        rows.some(finished) && action("清除已处理",queue.clear) );
}

function DownloadHistory({queue,state,count}) {
  const {rows,filter,native,folder,choosing,message}=state;
  const shown=rows.filter(row=>match(row,filter)).reverse();
  return h("div",{className:"space-y-1.5 rounded-lg border p-2"},
    native && h(Destination,{queue,folder,choosing,count}),
    message && h("p",{role:"alert",className:"break-all sciauto-banner-error"},message),
    rows.length>0 && h(DownloadFilters,{queue,filter,rows}),
    shown.length ? h("ul",{className:"max-h-60 overflow-y-auto space-y-1"},shown.map(row=>h(DownloadRow,{key:row.id,row,queue})))
      : h("p",{className:"text-muted-foreground"},rows.length?"此分类暂无记录":"暂无下载记录"));
}

export function DownloadPanel({queue}) {
  const state=React.useSyncExternalStore(queue.subscribe,queue.getSnapshot);
  const {rows,expanded}=state;
  const count=rows.filter(active).length, failed=rows.filter(row=>row.error).length;
  return h("section",{"aria-label":"项目下载",className:"min-w-0 text-xs"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-1"},
      h(Button,{type:"button",size:"sm",variant:"ghost","aria-expanded":expanded,onClick:queue.toggle},
        h(DownloadSvg,{className:"size-3.5"}),"下载记录",rows.length ? " ("+rows.length+")" : "",expanded?" ▴":" ▾"),
      h("span",{role:"status",className:"text-muted-foreground"},count>0 && count+" 项进行中 ",failed>0 && failed+" 项失败")),
    expanded && h(DownloadHistory,{queue,state,count}));
}
