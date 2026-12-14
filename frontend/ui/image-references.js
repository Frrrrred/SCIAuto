import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as Icon} from "./HugeiconsIcon-DCG0XTol.js";
import {h as Attachment} from "./svgExport-Yygh6tBp.js";
import {t as Cancel} from "./Cancel01Icon-BeNMMUFU.js";
const R=react(),h=R.createElement;
const types=["image/png","image/jpeg","image/webp"],maxFiles=4,maxBytes=10*1024*1024;

function accepted(file){
  if(!types.includes(file.type))return "请选择 PNG、JPEG 或 WebP";
  if(file.size>maxBytes||!file.size)return "每张参考图须为 1 字节至 10 MiB";
  return "";
}
export function useReferences(){
  const [items,show]=R.useState([]),[error,tell]=R.useState("");
  const current=R.useRef([]),picker=R.useRef(null);
  function replace(next){
    for(const item of current.current)if(!next.includes(item))URL.revokeObjectURL(item.url);
    current.current=next;show(next);
  }
  function add(files){
    const next=[...current.current];let message="";
    for(const file of files){
      if(next.length>=maxFiles){message="最多可添加四张参考图";break;}
      const reason=accepted(file);
      if(reason){message=reason;continue;}
      next.push({file,url:URL.createObjectURL(file)});
    }
    tell(message);replace(next);
  }
  function paste(event){
    const files=Array.from(event.clipboardData.files).filter(file=>file.type.startsWith("image/"));
    if(files.length){event.preventDefault();add(files);}
  }
  R.useEffect(()=>()=>{for(const item of current.current)URL.revokeObjectURL(item.url);},[]);
  return {items,error,picker,add,paste,remove:item=>replace(current.current.filter(other=>other!==item)),clear:()=>{replace([]);tell("");}};
}
export function ReferencePicker({draft,disabled}){
  return h(R.Fragment,null,
    h(Button,{type:"button",variant:"ghost",size:"icon","aria-label":"参考图",className:"size-7.5 transition-none",disabled:disabled||draft.items.length>=maxFiles,
      onClick:()=>draft.picker.current.click()},h(Icon,{icon:Attachment,strokeWidth:2})),
    h("input",{type:"file",ref:draft.picker,accept:types.join(","),multiple:true,className:"hidden",
      onChange:e=>{draft.add(Array.from(e.target.files));e.target.value="";}}));
}
export function DraftReferences({draft,disabled}){
  return h(R.Fragment,null,draft.error&&h("p",{role:"alert"},draft.error),draft.items.length>0&&h("div",{className:"flex flex-wrap gap-2 px-4 pt-3 pb-1","aria-label":"已选参考图"},
    draft.items.map(item=>h("div",{key:item.url,className:"group/ref relative size-14 overflow-hidden rounded-lg border bg-muted"},
      h("img",{src:item.url,alt:item.file.name,className:"size-full object-cover"}),
      h("button",{type:"button","aria-label":"移除参考图",disabled,onClick:()=>draft.remove(item),
        className:"absolute top-0.5 right-0.5 flex size-5 items-center justify-center rounded-full bg-background/90 opacity-0 group-hover/ref:opacity-100 focus-visible:opacity-100"},
        h(Icon,{icon:Cancel,size:12,strokeWidth:2}))))));
}

async function encode(file){
  const encoded=await new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(",")[1]);
    reader.onerror=()=>reject(new Error("参考图读取失败"));
    reader.readAsDataURL(file);
  });
  const bytes=new Uint8Array(await crypto.subtle.digest("SHA-256",await file.arrayBuffer()));
  const sha=Array.from(bytes,b=>b.toString(16).padStart(2,"0")).join("");
  return {sha,body:{encoded,mime:file.type}};
}
export function encodeReferences(items){
  return Promise.all(items.map(item=>encode(item.file)));
}

function SavedReference({scope,info,request}){
  const [url,set]=R.useState(""),[large,zoom]=R.useState(false),[error,tell]=R.useState("");
  R.useEffect(()=>{
    let active=true;
    request("image-reference-data",{...scope,position:info.position}).then(data=>{
      if(active)set("data:"+data.mime+";base64,"+data.encoded);
    }).catch(e=>{if(active)tell(e.message);});
    return ()=>{active=false;};
  },[scope.project,scope.intent,info.position,request]);
  return h("div",null,error&&h("p",{role:"alert"},error),url&&h("button",{type:"button",onClick:()=>zoom(!large),"aria-expanded":large,
    "aria-label":"查看参考图 "+(info.position+1)},
    h("img",{src:url,alt:"参考图 "+(info.position+1),className:large?"max-w-full object-contain":"size-14 rounded-lg object-cover"}),
    h("span",{className:"text-xs"},info.width+" × "+info.height)));
}
export function ReferenceHistory({project,intent,request}){
  const [items,set]=R.useState([]),[error,tell]=R.useState("");
  R.useEffect(()=>{
    let active=true;
    request("image-references",{project,intent}).then(rows=>{if(active)set(rows);}).catch(e=>{if(active)tell(e.message);});
    return ()=>{active=false;};
  },[project,intent,request]);
  if(error)return h("p",{role:"alert"},error);
  if(!items.length)return null;
  return h("section",{"aria-label":"已提交的参考图"},h("span",null,"参考图"),items.map(info=>
    h(SavedReference,{key:info.position,scope:{project,intent},request,info})));
}

