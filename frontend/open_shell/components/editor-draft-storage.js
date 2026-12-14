// The index is metadata only. Load source text solely after the user opens that file.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const R=react(),h=R.createElement;
const version=value=>typeof value==="string" && /^[a-f0-9]{32}$/.test(value);
const invalid=()=>Error("保留草稿的回执不符，请重新打开文件核对。");

function index(rows) {
  if(!Array.isArray(rows))throw invalid();
  const found=new Map();
  for(const row of rows) {
    if(!row?.path || typeof row.path!=="string" || !version(row.version) || found.has(row.path))throw invalid();
    found.set(row.path,row.version);
  }
  return found;
}

async function call(ctx,op,args) {
  const {request,project,chat}=ctx;
  const result=await request("editor-draft",{project,chat,op,args});
  if(op==="list" && result?.available===false)return null;
  if(result?.available!==true || result.op!==op || ["project","chat","role"].some(key=>result[key]!==ctx[key]))throw invalid();
  return result;
}

async function read(ctx,path,expected) {
  const result=await call(ctx,"read",{path,version:expected});
  if(result.path!==path || result.version!==expected || typeof result.draft!=="string" ||
     !/^[0-9a-f]{64}$/.test(result.sha) || !result.filekey || typeof result.filekey!=="string")throw invalid();
  return {draft:result.draft,filekey:result.filekey,sha:result.sha};
}

function storage(ctx,rows,set) {
  function record(path,value) {
    set(prev=>{
      if(prev.ctx!==ctx)return prev;
      const next=new Map(prev.rows);
      if(value)next.set(path,value);else next.delete(path);
      return {...prev,rows:next};
    });
  }
  async function keep(source,draft,expected) {
    const {item,origin,sha}=source;
    const result=await call(ctx,"keep",{item,sha,filekey:origin.filekey,draft,version:expected});
    if(result.path!==item.path || !version(result.version) || result.version===expected)throw invalid();
    record(item.path,result.version);
    return result.version;
  }
  async function clear(path,expected) {
    const result=await call(ctx,"clear",{path,version:expected});
    if(result.path!==path || result.version!==expected)throw invalid();
    record(path,null);
  }
  return {rows,read:(path)=>read(ctx,path,rows.get(path)),keep,clear};
}

export function useDraftStorage(s) {
  const {pid:project,chatId:chat,request}=s,role=s.project?.role;
  const enabled=[s.canRetain,project,chat,request,s.writable,role,s.subMode==="files"].every(Boolean);
  const [state,set]=R.useState({});
  const ctx=R.useMemo(()=>({project,chat,role,request}),[project,chat,role,request,enabled]);
  R.useLayoutEffect(()=>{
    if(!enabled)return;
    let live=true;
    call(ctx,"list",{}).then(data=>{
      if(live)set({ctx,rows:data && index(data.drafts)});
    }).catch(()=>{if(live)set({ctx,error:true});});
    return ()=>{live=false;};
  },[ctx]);
  if(!enabled)return null;
  if(state.ctx!==ctx)return {loading:true};
  return state.rows ? storage(ctx,state.rows,set) : {error:state.error};
}

export function RetainedDrafts({vault,disabled}) {
  const [status,set]=R.useState({});
  if(vault?.error)return h("p",{role:"status",className:"text-muted-foreground"},"暂时无法读取本机草稿，仍可在本次会话内编辑。");
  if(!vault?.rows?.size)return null;
  async function clear(path,id) {
    set({busy:true});
    try{await vault.clear(path,id);set({});}
    catch(error){set({error:error.message});}
  }
  return h("details",{className:"space-y-1 text-xs"},
    h("summary",{className:"cursor-pointer text-muted-foreground"},"本机保留草稿（"+vault.rows.size+"）"),
    status.error && h("p",{role:"alert"},status.error),
    [...vault.rows].map(([path,id])=>h("div",{key:path,className:"flex items-center justify-between gap-2"},
      h("span",{title:path,className:"min-w-0 truncate"},path),
      h(Button,{type:"button",size:"sm",variant:"ghost","aria-label":"清除保留草稿 "+path,
        disabled:disabled || status.busy,onClick:()=>clear(path,id)},"清除"))));
}
