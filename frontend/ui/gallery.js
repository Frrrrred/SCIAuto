import {downloadFile,decodeBase64Bytes} from "./sciauto-downloads.js";
import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {i as je,r as Me,s as Ne,t as Pe} from "./dialog-BEGGaoOE.js";
import {t as N} from "./HugeiconsIcon-DCG0XTol.js";
import {t as F} from "./Copy01Icon-DrPxamgF.js";
import {n as M} from "./getPseudoElementBounds-CQzGsvIk.js";
import {encodeReferences,ReferenceHistory} from "./sciauto-image-references.js";
import * as eventStreamMod from "./sciauto-event-stream.js";
const subscribeEvents=eventStreamMod.subscribeEvents||(()=>()=>{});
const X=jsx(),O=Button,Bc=()=>"矢量图详情",kc=()=>"图像详情",$t=()=>"提示词",Ce=()=>"已复制",xe=()=>"复制";
const React=react(),h=React.createElement;
const status={pending:"已登记，正在等待结果",ready:"已保存",failed:"生成失败",unknown:"结果未确认",cancelled:"已取消"};

function previousIntent(key){
  try{return JSON.parse(sessionStorage.getItem(key))||{};}catch{return {};}
}
function lastIntent(project,prompt,references,count,aspectRatio){
  const key="sciauto.image.intent."+project,stored=previousIntent(key);
  const fields={prompt,references,count,aspectRatio};
  const prior={references:"",count:1,aspectRatio:"1:1",...stored};
  if(stored.id && Object.keys(fields).every(k=>prior[k]===fields[k]))return stored.id;
  const id=crypto.randomUUID().replaceAll("-","");
  sessionStorage.setItem(key,JSON.stringify({id,...fields}));return id;
}
function useGalleryPolling(items,sending,refresh){
  const pending=sending || items.some(item=>item.state==="pending");
  React.useEffect(()=>{if(pending){const id=setInterval(refresh,sending?450:2500);return ()=>clearInterval(id);}},[pending,sending]);
}
function useGalleryRows(project,request,sending){
  const [items,setItems]=React.useState([]),[role,setRole]=React.useState("reader");
  const [notice,tell]=React.useState("");
  const live=React.useRef(true),revision=React.useRef(0);
  async function refresh(){
    const serial=++revision.current;
    try{
      const value=await request("image-gallery",{project});
      if(!live.current || serial!==revision.current)return;
      setItems(value.items);setRole(value.role);
    }catch(e){
      if(!live.current || serial!==revision.current)return;
      setItems([]);setRole("reader");tell(e.message);
    }
  }
  React.useEffect(()=>{
    live.current=true;
    let unsub=null;
    if(project){
      refresh();
      window.addEventListener("focus",refresh);
      unsub=subscribeEvents({topics:["files","turn","gallery"],project},refresh);
    }
    return ()=>{live.current=false;window.removeEventListener("focus",refresh);unsub?.();};
  },[project]);
  useGalleryPolling(items,sending,refresh);
  return {items,notice,tell,live,refresh,writable:role!=="reader"};
}
async function sendImage(project,prompt,items,request,live,count,aspectRatio,operation){
  const refs=await encodeReferences(items);
  if(!live.current)return null;
  const id=lastIntent(project,prompt,refs.map(r=>r.sha).join(","),count,aspectRatio);
  operation.id=id;
  return request("generate-image-batch",{project,intent:id,prompt,references:refs.map(r=>r.body),count,aspectRatio});
}
function reportImage(project,job,tell){
  tell(job.detail||status[job.state]);
  if(job.state!=="ready")return false;
  const key="sciauto.image.intent."+project;
  if(previousIntent(key).id===job.id)sessionStorage.removeItem(key);
  return true;
}
async function performImage(control,operation,work){
  const {rows,busy,setSending,project}=control;
  if(busy.current || !rows.writable)return false;
  const current=()=>rows.live.current && busy.current===operation;
  busy.current=operation;setSending(true);rows.tell("正在提交图像任务…");
  try{
    const job=await work(operation);
    return current() && reportImage(project,job,rows.tell);
  }catch(e){if(current())rows.tell(e.message);return false;}
  finally{if(current()){busy.current=null;setSending(false);await rows.refresh();}}
}
async function cancelImage(control,job){
  const {rows,busy,setSending,request,project}=control;
  try{
    const result=await request("cancel-image-attempt",{project,intent:job.id,attempt:job.attempt});
    if(!rows.live.current)return;
    if(result.state==="cancelled" && busy.current?.id===job.id){busy.current=null;setSending(false);}
    rows.tell(result.detail||status[result.state]);await rows.refresh();
  }catch(e){if(rows.live.current)rows.tell(e.message);}
}
export function useGallery(project,request){
  const busy=React.useRef(null),[sending,setSending]=React.useState(false);
  const rows=useGalleryRows(project,request,sending),control={rows,busy,setSending,project,request};
  function generate(prompt,items=[],count=1,ratio="1:1"){
    return performImage(control,{},op=>sendImage(project,prompt,items,request,rows.live,count,ratio,op));
  }
  function retry(job){
    return performImage(control,{id:job.id},()=>request("retry-image",{project,intent:job.id,attempt:job.attempt}));
  }
  return {...rows,sending,generate,retry,cancel:job=>cancelImage(control,job)};
}
function DetailFooter({references,onEdit,onReuse,onDownload,vector}){
  return h("div",{className:"mt-auto flex flex-wrap gap-2 border-t p-4"},references,
    onEdit&&h(O,{variant:"outline",size:"sm",onClick:onEdit},"编辑 SVG"),
    onReuse&&h(O,{variant:"outline",size:"sm",onClick:onReuse},"重用提示词"),
    h(O,{variant:"outline",size:"sm",onClick:onDownload},vector?"导出 SVG":"保存 PNG"));
}
function imageProperties(vector,size,aspectRatio){
  const fields=[{label:"文件类型",value:vector?"SVG":"PNG"}];
  if(size)fields.push({label:"尺寸",value:size.join(" × ")});
  if(aspectRatio)fields.push({label:"比例",value:aspectRatio==="auto"?"Auto":aspectRatio});
  return fields;
}
export function ImageDetail({image:e,onOpenChange:t,onEdit,onReuse,onDownload,references}){
  const [o,copied]=React.useState(false),[notice,tell]=React.useState(""),[size,setSize]=React.useState(null);
  const c=e.kind==="vector",ratio=size?size[0]/size[1]:1;
  const d={width:"min(100%, calc(100cqh * "+ratio+"))",aspectRatio:ratio};
  const measure=event=>{const img=event.currentTarget;setSize([img.naturalWidth,img.naturalHeight]);};
  const h=async()=>{try{await navigator.clipboard.writeText(e.prompt);copied(true);}catch(err){tell(err.message);}};
  const g=imageProperties(c,size,e.aspectRatio);
  const footer=React.createElement(DetailFooter,{references,onEdit,onReuse,onDownload,vector:c});
  return React.createElement(OriginalDetail,{e,t,o,c,d,g,h,measure,footer,notice});
}
function OriginalDetail({e,t,o,c,d,g,h,measure,footer,notice}){
  /* ORIGINAL_DETAIL */
}
export function ImageTile({label,load,identity,onOpen,ratio}){
  const [pixels,setPixels]=React.useState(null);
  const tile=React.useRef(null),[src,set]=React.useState(""),[error,fail]=React.useState("");
  React.useEffect(()=>{
    let live=true;
    const observer=new IntersectionObserver(entries=>{
      if(!entries.some(r=>r.isIntersecting))return;
      observer.disconnect();load().then(data=>{if(live)set(data.url);}).catch(e=>{if(live)fail(e.message);});
    });
    observer.observe(tile.current);
    return ()=>{live=false;observer.disconnect();};
  },[identity]);
  async function open(){
    try{const image=await load();set(image.url);fail("");onOpen(image);}
    catch(e){set("");fail(e.message);}
  }
  return h("button",{ref:tile,type:"button","aria-label":label,style:ratio?{aspectRatio:pixels||ratio}:undefined,onClick:open,className:"relative block aspect-square w-full overflow-hidden rounded-xl bg-muted"},
    src&&h("img",{src,alt:label,draggable:false,onLoad:e=>setPixels(e.currentTarget.naturalWidth+" / "+e.currentTarget.naturalHeight),className:"size-full object-cover"}),error&&h("span",{role:"alert"},error));
}
function Picture({project,job,request,onReuse}){
  const [image,open]=React.useState(null);
  async function load(){
    const data=await request("image-data",{project,intent:job.id});
    return {kind:"raster",prompt:job.prompt,aspectRatio:job.aspectRatio,url:"data:image/png;base64,"+data.png};
  }
  function download(){
    const bytes=decodeBase64Bytes(image.url.split(",")[1]);
    return downloadFile("SCIAuto-"+job.id+".png",new Blob([bytes],{type:"image/png"}));
  }
  return h(React.Fragment,null,h(ImageTile,{ratio:job.aspectRatio==="auto"?"4 / 3":job.aspectRatio?.replace(":"," / "),label:"查看图片 "+job.prompt+(job.count?" "+job.position+"/"+job.count:""),load,identity:project+job.id,onOpen:open}),
    image&&h(ImageDetail,{image,onOpenChange:visible=>{if(!visible)open(null);},onDownload:download,
      references:h(ReferenceHistory,{project,intent:job.intent||job.id,request}),
      onReuse:()=>{onReuse(job.prompt);open(null);}}));
}
function AttemptLog({job,project,request}){
  const [entries,setEntries]=React.useState([]),[error,fail]=React.useState("");
  async function show(event){
    if(!event.currentTarget.open)return;
    try{setEntries(await request("image-attempts",{project,intent:job.intent||job.id}));fail("");}
    catch(e){fail(e.message);}
  }
  return h("details",{onToggle:show,className:"mt-1 text-xs text-muted-foreground"},
    h("summary",{className:"cursor-pointer"},"执行记录"),h("p",null,"任务 "+(job.intent||job.id)),error&&h("p",{role:"alert"},error),
    h("ol",null,entries.map(entry=>h("li",{key:entry.attempt,"data-attempt":entry.attempt},
      "第 "+entry.attempt+" 次 · "+status[entry.state],h("p",null,entry.detail),h("p",null,entry.closed||entry.opened||"原记录未保存时间")))));
}
function JobActions({job,gallery}){
  if(!gallery.writable)return null;
  if(job.state==="pending")return h(Button,{size:"sm",variant:"ghost",onClick:()=>gallery.cancel(job)},"取消");
  if(job.canRetry)return h(Button,{size:"sm",variant:"outline",disabled:gallery.sending,onClick:()=>gallery.retry(job)},"重试");
  return null;
}
function reviewAdvice(job){
  if(job.state==="failed"&&!job.canRetry)return "旧记录不足以确认请求被拒绝，请核对供应商记录。";
  if(job.state!=="unknown")return "";
  return job.detail.includes("核对")?"本机不会自动重发。":"请核对供应商记录，本机不会重发。";
}
function JobReceipt({job,gallery,project,request}){
  const advice=reviewAdvice(job);
  return h(React.Fragment,null,
    h("p",{className:"text-xs text-muted-foreground"},status[job.state],job.detail?" · "+job.detail:""),
    advice&&h("p",{className:"text-xs text-muted-foreground"},advice),
    h(JobActions,{job,gallery}),
    h(AttemptLog,{key:job.attempt+"-"+job.state,job,project,request}));
}
export function ImageGallery({project,request,gallery,onReuse}){
  return h("div",{className:"w-full py-4","aria-label":"工程图库"},
    h("div",{className:"grid grid-cols-2 gap-3 md:grid-cols-4"},gallery.items.map(job=>
      h("article",{key:job.id,"data-image-job":job.id,"data-state":job.state,className:"min-w-0 rounded-lg border p-2"},
        job.state==="ready" && h(Picture,{project,job,request,onReuse}),
        h("p",{className:"truncate text-sm","data-sciauto-tip":job.prompt},job.prompt,job.count?" · "+job.position+"/"+job.count:""),
        h(JobReceipt,{job,gallery,project,request})))), 
    h(Button,{size:"sm",variant:"ghost",onClick:gallery.refresh},"刷新图库"));
}
