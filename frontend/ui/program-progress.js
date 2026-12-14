import { n as react } from "./sciauto-jsx-runtime.js";

const React=react(), h=React.createElement;
const interval=3000;
const languages=new Map([["python","Python"],["r","R"]]);
const sources=new Map([["staged","暂存中"],["checkpoint","已保存"]]);

function batchCount({completed,total}) {
  if (!Number.isSafeInteger(completed) || !Number.isSafeInteger(total)) return "";
  return completed>=0 && completed<=total && total>0 ? completed+"/"+total : "";
}

function program(value,nodeId) {
  if (!value?.nodeId || (nodeId && value.nodeId!==nodeId)) return;
  const language=languages.get(value.language);
  if (!language) return;
  const count=batchCount(value);
  if (!count && value.active!==true) return;
  return {language,count,source:sources.get(value.source),active:value.active===true};
}

export function activeProgram(value,nodeId) {
  return program(value,nodeId)?.active;
}

export function nodeBatch(node) {
  if (!["done","completed","running"].includes(node.status)) return "";
  const batch=program(node.programProgress,node.id);
  if (!batch?.count) return "";
  return "批次 "+batch.count+(batch.source?" · "+batch.source:"");
}

export function ProgramProgress({value,nodeId}) {
  const batch=program(value,nodeId);
  if (!batch) return null;
  const {language,count,source}=batch;
  const timestamp=Date.parse(value.updatedAt);
  const time=Number.isFinite(timestamp)?new Date(timestamp):null;
  return h("div",{className:"flex flex-wrap items-center gap-2 text-[11px] tabular-nums",
      "data-program-progress":value.nodeId,role:"status"},
    h("span",{className:"font-medium text-foreground"},language+(count?" 批次 "+count:" · 等待批次进度")),
    source && h("span",{className:"text-muted-foreground"},source),
    time && h("time",{className:"text-muted-foreground",dateTime:value.updatedAt,title:time.toLocaleString()},
      time.toLocaleTimeString("zh-CN",{hour12:false})+" 更新"));
}

async function sample(read,visible,report,delay) {
  try {
    await read(visible);
    if (visible()) report(false);
    return interval;
  } catch {
    // Leave the last timestamp visible during brief local service outages.
    if (visible()) report(true);
    return Math.min(30000,delay*2);
  }
}

function watchVisible(read,report) {
  let timer,closed=false,pending=false,delay=interval;
  const doc=globalThis.document ?? {};
  const visible=()=>!closed && doc.visibilityState!=="hidden";
  function schedule() {
    if (visible()) timer=setTimeout(refresh,delay);
  }
  async function refresh() {
    if (!visible() || pending) return;
    pending=true;
    delay=await sample(read,visible,report,delay);
    pending=false;
    schedule();
  }
  function visibilityChanged() {
    clearTimeout(timer);
    void refresh();
  }
  schedule();
  doc.addEventListener?.("visibilitychange",visibilityChanged);
  return ()=>{
    closed=true;
    clearTimeout(timer);
    doc.removeEventListener?.("visibilitychange",visibilityChanged);
  };
}

// Re-rendering the same view must neither postpone the next sample nor fork another loop.
export function useProgramRefresh(scope,read) {
  const latest=React.useRef(read);
  const [failed,setFailed]=React.useState(null);
  latest.current=read;
  React.useLayoutEffect(()=>{
    if (scope) return watchVisible(current=>latest.current(current),error=>setFailed(error?scope:null));
  },[scope]);
  return scope && failed===scope ? "批次进度暂未更新，正在重试。" : "";
}
