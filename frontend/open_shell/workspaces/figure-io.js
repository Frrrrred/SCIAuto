import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { downloadArtifact } from "../components/project-downloads.js";
import { encodeBytesBase64, makeIntent } from "../api/rpc-client.js";
import { usePreviewJob } from "../components/pdf-preview.js";
import { StudioSelect } from "../../ui/studio-primitives.js";

const React=react(), h=React.createElement;

async function digest(bytes) {
  const hash=await crypto.subtle.digest("SHA-256",bytes);
  return Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,"0")).join("");
}

function decode(value) {
  return Uint8Array.fromBase64 ? Uint8Array.fromBase64(value) : Uint8Array.from(atob(value),c=>c.charCodeAt(0));
}

async function checkedPlot(item) {
  if (typeof item?.png!=="string" || !item.png.startsWith("iVBORw0KGgo") ||
      await digest(decode(item.png))!==item.sha256) throw Error("绘图结果内容或摘要不符");
  return item.png;
}

async function runPlot(send,project,chat,code,intent) {
  const output=await send("lab-resources",{project,op:"r18-front",args:{action:"run-figure-script",chat,code,intent}});
  if (output?.intent!==intent || output.codeSha!==await digest(new TextEncoder().encode(code)))
    throw Error("绘图回执与当前脚本不符");
  if (output.ok!==true || output.status!=="ok") {
    const error=Error(output.error?.message || output.error || "绘图未完成");
    error.finished=["error","ok","unconfirmed"].includes(output.status);
    throw error;
  }
  if (!Array.isArray(output.figures) || !output.figures.length) throw Error("脚本没有输出图件");
  const images=[];
  for (const item of output.figures) images.push(await checkedPlot(item));
  const log=[output.stdout,output.stderr,output.display,output.truncated && "输出已截断"].filter(x=>typeof x==="string"&&x).join("\n");
  return {images,log};
}

export function usePlot(project,chat,request,writable) {
  const job=usePreviewJob(request);
  const [state,set]=React.useState({});
  const attempt=React.useRef(null);
  React.useLayoutEffect(()=>{
    job.cancel();
    set({});
    attempt.current=null;
  },[project,chat,writable]);
  function run(code) {
    if (!project || !chat || !request || !writable || !code.trim() || state.busy) return;
    if (attempt.current?.code!==code) attempt.current={code,intent:makeIntent()};
    const {intent}=attempt.current;
    return job.run(async (send,signal)=>{
      set({busy:true});
      const result=await runPlot(send,project,chat,code,intent);
      if (!signal.aborted) {
        attempt.current=null;
        set({...result,index:0});
      }
    },error=>{
      if (error.finished) attempt.current=null;
      set({error:error.message});
    });
  }
  return {...state,run,clear:()=>set({}),select:index=>set(prev=>({...prev,index}))};
}

export function PlotOutput({plot,downloads}) {
  const [problem,fail]=React.useState("");
  if (plot.error) return h("p",{role:"alert",className:"sciauto-banner-error text-xs"},plot.error);
  if (!plot.images) return null;
  const png=plot.images[plot.index];
  function save() {
    if (!downloadArtifact(downloads,"plot-"+(plot.index+1)+".png",png,"image/png")) fail("未能启动下载");
  }
  return h("section",{className:"max-h-96 overflow-auto space-y-2 p-2 text-xs"},
    h("div",{role:"status"},"本次输出 "+plot.images.length+" 张图，未写入工程文件，请按需下载。"),
    plot.images.length>1 && h(StudioSelect,{"aria-label":"选择脚本输出",value:String(plot.index),
      onChange:e=>plot.select(Number(e.target.value))},plot.images.map((_,i)=>h("option",{key:i,value:String(i)},"图 "+(i+1)))),
    h(Button,{size:"sm",onClick:save},"下载 PNG"),
    problem && h("span",{role:"alert"},problem),
    h("img",{src:"data:image/png;base64,"+png,alt:"脚本输出图 "+(plot.index+1),className:"max-w-full"}),
    plot.log && h("pre",{className:"whitespace-pre-wrap"},plot.log));
}

export function svgDetail(record) {
  if (!record?.svg || !/<svg[\s>]/i.test(record.svg) || !record.version) throw Error("图件或版本缺失");
  return {...record,kind:"svg",src:"data:image/svg+xml;charset=utf-8,"+encodeURIComponent(record.svg)};
}

export async function bitmap(project,item,send) {
  const res=await send("host-download",{project,item});
  const ext=item.path.split(".").pop().toLowerCase();
  const mime="image/"+(ext==="jpg"?"jpeg":ext);
  if (!res?.blob?.size) throw Error("未收到图片内容");
  const b64=encodeBytesBase64(await res.blob.arrayBuffer());
  return {kind:"raster",b64,mime,src:"data:"+mime+";base64,"+b64};
}

export async function readVector(project,item,send) {
  const data=await send("vector",{project,image:item.id});
  if (data?.id!==item.id || (item.version && data.version!==item.version)) throw Error("图件标识或版本不符，请刷新图库");
  const chat=data.codeChat || data.scienceChat;
  if (!chat) return svgDetail(data);
  const record=await send(data.codeChat?"panel-version":"science-version",{project,chat,image:item.id,version:data.version});
  if (record?.version!==data.version || (record.id && record.id!==item.id)) throw Error("绘图代码与图件版本不符");
  return svgDetail({...data,...record});
}

export async function figureContent(project,item,send) {
  if (item.isDiskSvg) {
    const data=await send("host-edit-source",{project,item:item.diskItem});
    return svgDetail({svg:data?.text,version:data?.sha});
  }
  if (item.diskItem) return bitmap(project,item.diskItem,send);
  if (item.isVector) return readVector(project,item,send);
  const data=await send("image-data",{project,intent:item.id});
  const b64=data?.png || data?.data || data?.base64;
  if (typeof b64!=="string" || !b64 || (item.sha256 && data.sha256!==item.sha256)) throw Error("图片内容或版本不符");
  const mime=data.mime || "image/png";
  return {kind:"raster",b64,mime,src:"data:"+mime+";base64,"+b64};
}

// The list owns metadata only. Keep the current pixels and any confirmed edit here.
export function useFigureDetail(pid,item,request) {
  const [state,set]=React.useState({});
  const job=usePreviewJob(request);
  React.useLayoutEffect(()=>{
    if (item && state.item===item && state.saved && state.request===request) return;
    if (state.item) set({});
    if (!item) return;
    job.run(async (send,signal)=>{
      const detail=await figureContent(pid,item,send);
      if (!signal.aborted) set({item,detail});
    },err=>set({item,error:err.message || "无法读取图件"}));
    return job.cancel;
  },[pid,item,request]);
  function confirm(result) {
    const next={...item,version:result.version,diskItem:result.diskItem || item.diskItem};
    set({item:next,detail:svgDetail({...state.detail,...result}),saved:true,request});
    return next;
  }
  return state.item===item ? {...state,confirm} : {};
}

async function packageFile(scope,send) {
  let payload=await send("figure-package",scope);
  if (payload?.blob?.type.includes("json")) payload=JSON.parse(await payload.blob.text());
  const blob=payload?.blob || (payload?.base64 && new Blob([decode(payload.base64)],{type:"application/zip"}));
  if (!blob || await blob.slice(0,4).text()!=="PK\u0003\u0004") throw Error("图件复算包内容无效");
  return {name:payload.name || scope.image+".figure",data:blob};
}

export function FigureExport({item,detail,project,request,downloads}) {
  const job=usePreviewJob(request);
  const [status,set]=React.useState({});
  if (!item || !detail?.src) return null;
  const chat=detail.codeChat || detail.scienceChat;
  const name=item.diskItem?.name || item.id+(detail.svg?".svg":".png");
  function save() {
    job.run(async (send,signal)=>{
      set({busy:true});
      const raw=detail.svg ? new Blob([detail.svg],{type:"image/svg+xml"}) : detail.b64;
      const file=chat ? await packageFile({project,chat,image:item.id,version:detail.version},send) : {name,data:raw};
      signal.throwIfAborted();
      if (!downloadArtifact(downloads,file.name,file.data,detail.mime)) throw Error("未能启动下载");
      set({});
    },error=>set({error:error.message}));
  }
  return h("div",{className:"flex items-center gap-1"},
    h(Button,{size:"sm",variant:"outline",className:"rounded-full gap-1",onClick:save,disabled:!!status.busy},
      chat?"导出 .figure 包":"导出原图"),
    status.error && h("span",{role:"alert",className:"text-xs text-destructive"},status.error));
}
