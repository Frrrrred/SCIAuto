import {n as officeType,r as se} from "./fileTypes-CPgo7aTH.js";
import {downloadFile,decodeBase64Bytes} from "./sciauto-downloads.js";
import {t as dom} from "./react-dom-CBIAH_7q.js";
import {t as Ye} from "./Copy01Icon-DrPxamgF.js";
import {t as V} from "./ArrowLeft02Icon-DeqCY5wv.js";
import {t as _e} from "./ArrowRight02Icon-CvZp4AZm.js";
import {t as rt} from "./Search01Icon-uevAzKav.js";
import {t as Ie} from "./Cancel01Icon-BeNMMUFU.js";
import {i as qt,n as Jt,r as Yt,t as Xt} from "./input-group-CvADRNpq.js";
import {t as Wt} from "./kbd-33MSMCjP.js";
import {t as Zt} from "./useRender-JW--EOHR.js";
import {v as x} from "./sciauto-button-primitive.js";
import {a as zt,h as Bt,i as Vt,r as Ht,t as Ut} from "./dropdown-menu-Dargi7P8.js";
import {FileTabs} from "./sciauto-file-tabs.js";
import {Molecule} from "./sciauto-molecule.js";
import {tryStructurePreview} from "./sciauto-molecule-input.js";
import {mediaType,loadMedia,MediaPlayer} from "./sciauto-host-media.js";
import {Reply} from "./sciauto-conversation.js";
import {TableGrid} from "./TableGrid-Bt8idaRQ.js";
import {ScientificFileViewer} from "./sciauto-science-viewers.js";
const CE=dom(),kb=()=>"预览",lt=()=>"下载",Bb=()=>"打包下载",Pe=()=>"复制路径",yx=()=>"显示位置";
const xe="shrink-0",W="h-7 gap-1.5 text-[13px]",Gt=false,Y_=()=>"后退",ov=()=>"前进",Ov=()=>"更多位置",_v=()=>"路径",Ww=()=>"清除搜索";
const Xe=Ne,S=rt,oe=uF,L=gF,P=bF,yt=Be,Tt=Ve,rD=200,bS=()=>"–";
const Ax=()=>"类型",Vx=()=>"大小",Qx=()=>"修改时间",lS=()=>"所在位置",$S=()=>"文件",uC=()=>"子目录";
const Dt=["figure","table","doc","code"],St={figure:()=>"图像",table:()=>"表格",doc:()=>"文档",code:()=>"代码",other:()=>"其他"};
const tT=()=>"搜索范围",CT=()=>"整个项目",fT=()=>"文件类型",HS=()=>"全部类型",Nw=()=>"搜索文件",PT=()=>"未找到匹配的文件",GT=()=>"搜索整个项目",nE=()=>"仅显示部分结果，已达到索引上限";
const Y=value=>new Date(value).toLocaleString(),q=value=>value<1024?value+" B":(value/1024).toLocaleString(undefined,{maximumFractionDigits:1})+" KiB";
const HostDirectory=Q.createContext(null);
function bt(project,path){
  const files=Q.useContext(HostDirectory);
  const items=files?.[project+"/"+path]?.items;
  return {data:items && {entries:items.map(row=>({...row,type:row.directory?"dir":"file"}))}};
}
function R({name,dir,className}){
  return h(Ke,{icon:dir?Je(name,false):qe(name),className});
}
function le(){
  const [slot,set]=Q.useState(null);
  Q.useLayoutEffect(()=>set(document.getElementById("sciauto-host-toolbar")),[]);
  return slot;
}
const HostItem=Q.createContext(null);
function N({path,size}){
  const {project,item,request}=Q.useContext(HostItem),[picture,set]=Q.useState(null);
  Q.useEffect(()=>{
    set(null);
    if(!/\.(png|jpe?g|gif|webp)$/i.test(path)||size>10485760)return;
    const abort=new AbortController();
    request("host-preview",{project:project.id,item},abort.signal).then(data=>{
      if(!abort.signal.aborted && data.kind==="image")set("data:"+data.mime+";base64,"+data.base64);
    }).catch(()=>{});
    return ()=>abort.abort();
  },[project.id,item.ticket,path,size,request]);
  return h(M,null,picture?h("img",{alt:item.name,src:picture,className:"size-full object-contain"}):h(R,{name:item.name,className:"size-9"}));
}
function rank(C,j,ae,E){
  /* ORIGINAL_RANK */
}
function hostMenu(project,row,actions,open){
  const b=project,x=true,R=open,ue=()=>actions.preview(row.ref.entry),xt=()=>actions.download(row.ref.entry);
  const Et={download:xt},fe=(root,path)=>actions.copy(Tt(root,path));
  const menu=/* ORIGINAL_MENU */;
  const original=menu(row);
  if(!row.ref.entry||project?.role==="reader")return original;
  const item=row.ref.entry,clip=actions.clipboard;
  return h(Q.Fragment,null,original,h(U,{className:W,onClick:()=>actions.rename(item)},"重命名"),
    h(U,{className:W,onClick:()=>clip.copy(item)},"复制"),
    h(U,{className:W,onClick:()=>clip.cut(item)},"剪切"),
    h(U,{className:W,onClick:()=>actions.remove(item)},"删除"),
    item.directory&&clip.item&&h(U,{className:W,onClick:()=>clip.paste(item)},"粘贴"));
}
const officeFamilies=new Set(["word","cell","slide"]);
async function fileCommand(request,action,args,signal){
  if(action==="host-preview" && officeFamilies.has(officeType(args.item.path))){
    const {blob}=await request("host-office-pdf",args,signal);
    return {kind:"pdf",source:blob,office:true};
  }
  if(action==="host-preview"){
    const structure=tryStructurePreview(request,args,signal,se(args.item.name));
    if(structure)return structure;
  }
  const mime=action==="host-preview" && mediaType(args.item.path);
  if(mime)return loadMedia(request,args,signal,mime);
  const value=await request(action,args,signal);
  if(value.kind==="pdf")value.source=(await request("host-download",args,signal)).blob;
  return value;
}
async function copyPath(path,tell){
  try{await navigator.clipboard.writeText(path);tell("已复制路径");}
  catch{tell("无法写入剪贴板");}
}
function useFileActions(project,request){
  const controller=Q.useRef(null),[preview,show]=Q.useState(null),[notice,tell]=Q.useState(""),[busy,setBusy]=Q.useState("");
  const previewTarget=Q.useRef(null);
  function clear(){previewTarget.current=null;controller.current?.abort();show(null);tell("");setBusy("");}
  Q.useEffect(()=>()=>controller.current?.abort(),[]);
  async function load(action,item,apply,path){
    controller.current?.abort();tell("");
    const current=new AbortController();controller.current=current;
    setBusy(action==="host-download"?"正在准备下载":"正在读取文件");
    try{
      if(path!==undefined)item=await request("follow-move",{project:project.id,item,path},current.signal);
      const value=await fileCommand(request,action,{project:project.id,item},current.signal);
      if(!current.signal.aborted)await apply(value,item,current.signal);
    }catch(error){if(!current.signal.aborted)tell(error.message);}
    finally{if(controller.current===current)setBusy("");}
  }
  function openPreview(item,path){
    previewTarget.current={item,path:path??item.path};
    show(null);
    return load("host-preview",item,(data,opened)=>{
      previewTarget.current={item:opened,path:opened.path};
      show({item:opened,...data});
    },path);
  }
  function relocate(before,after){
    const active=previewTarget.current;
    if(!active)return;
    const next=movedPath(active.path,before,after);
    if(next!==active.path)openPreview(active.item,next);
  }
  function observe(captured,status){
    if(!captured||captured!==previewTarget.current)return;
    if(status.error){clear();tell(status.error);return;}
    if(status.item?.path===captured.path&&status.item.ticket!==captured.item.ticket&&!busy)openPreview(status.item);
  }
  return {view:preview,notice,busy,clear,relocate,observe,target:()=>previewTarget.current,copy:path=>copyPath(path,tell),
    worker:item=>load("worker-member",item,async(data,_,signal)=>{
      const raw=decodeBase64Bytes(data.base64);
      const file=new Blob([raw],{type:"application/octet-stream"});
      if(await downloadFile(item.name,file,signal))tell("受限 Worker 已读取 "+data.size+" 字节 · SHA-256 "+data.sha256);
    }),
    preview:item=>openPreview(item),
    download:item=>load("host-download",item,({name,blob},_,signal)=>downloadFile(name,blob,signal))};
}
function PreviewSurface({view,close,download,project,request,opened}){
  Q.useEffect(()=>{
    const escape=e=>{if(e.key==="Escape"&&!e.defaultPrevented&&!document.querySelector("dialog[open]"))close();};
    window.addEventListener("keydown",escape);
    return ()=>window.removeEventListener("keydown",escape);
  },[close]);
  const tab={id:view.item.path,label:view.item.name,icon:File};
  return h("section",{"aria-label":"文件预览","data-member-path":view.item.path,className:"flex min-h-0 flex-1 flex-col"},
    h("header",{className:"flex h-12 shrink-0 items-center gap-2 border-b px-4"},h(FileTabs,{tabs:[tab],active:tab.id,onActivate:()=>{},onClose:close,onCloseMany:ids=>{if(!ids.length)close();}}),
      view.editable&&project&&project.role!=="reader"&&h(HostEdit,{key:view.item.ticket,project,item:view.item,request,opened}),
      h(b,{variant:"ghost",size:"sm","aria-label":"关闭预览",onClick:close},"×")),
    view.office&&h("p",{className:"px-4 pt-2 text-xs text-muted-foreground"},"只读 PDF 预览 · LibreOffice"),
    h("div",{className:"flex min-h-0 flex-1 flex-col overflow-auto p-4"},h(PreviewBody,{view,download,project,request})));
}
function TextContent({view}){
  const name=view.item.name;
  if(/\.(csv|tsv)$/i.test(name))return h(TableGrid,{text:view.text,tsv:/\.tsv$/i.test(name),onChange:null});
  if(/\.md$/i.test(name))return h(Reply,{text:view.text});
  return h("pre",{className:"whitespace-pre-wrap break-words"},view.text);
}
const PdfViewer=Q.lazy(()=>import("./sciauto-host-pdf.js"));
const SequenceViewer=Q.lazy(()=>import("./SequenceViewer-BkuViMGg.js").then(m=>({default:m.SequenceViewer})));
const VolumeViewer=Q.lazy(()=>import("./VolumeViewer-C53yuTYk.js").then(m=>({default:m.VolumeViewer})));
const MeshViewer=Q.lazy(()=>import("./MeshViewer-BZ7Z3byB.js").then(m=>({default:m.MeshViewer})));
const ArrayViewer=Q.lazy(()=>import("./ArrayViewer-Xz7BNz3-.js").then(m=>({default:m.ArrayViewer})));
const spatialViewers=new Map([
  ["array",[ArrayViewer,"正在载入科学数组"]],
  ["mesh",[MeshViewer,"正在载入网格"]],
  ["volume",[VolumeViewer,"正在载入体数据"]],
]);
function PreviewBody({view,download,project,request}){
  const spatial=spatialViewers.get(view.kind);
  if(spatial){
    const [Viewer,loading]=spatial;
    return h(Q.Suspense,{fallback:h("p",{role:"status"},loading)},
      h(Viewer,{key:view.item.ticket,bytes:view.data,name:view.item.name}));
  }
  if(view.kind==="sequence")return h(Q.Suspense,{fallback:h("p",{role:"status"},"正在载入序列查看器")},h(SequenceViewer,{key:view.item.ticket,text:view.data,name:view.item.name}));
  if(view.kind==="molecule")return h(Molecule,{key:view.item.ticket,view});
  if(view.kind==="media")return h(MediaPlayer,{key:view.item.ticket,view,download});
  if(view.kind==="pdf")return h(Q.Suspense,{fallback:h("p",{role:"status"},"正在载入 PDF")},h(PdfViewer,{source:view.source}));
  if(view.kind==="image")return h("img",{src:"data:"+view.mime+";base64,"+view.base64,alt:view.item.name,className:"mx-auto max-h-full max-w-full object-contain"});
  if(view.kind==="binary"){
    if(project?.id && request && (se(view.item.name)==="density" || /\.(mrc|map|rec|ccp4|nii|nii\.gz|dcm|dicom|sav|zsav)$/i.test(view.item.name))){
      return h(ScientificFileViewer,{key:view.item.ticket,project:project.id,file:view.item,request});
    }
    return h("div",null,h("p",null,"此文件无法在本机预览"),h(b,{onClick:()=>download(view.item)},"下载"));
  }
  return h(Q.Fragment,null,view.truncated && h("p",{role:"status"},"仅显示前 64 KiB，下载可获取完整文件。"),
    h(TextContent,{view}));
}
function FileDetails({project,item,actions,request,reveal}){
  const ctx={state:"online",project,actions:{preview:()=>actions.preview(item),download:()=>actions.download(item)}};
  return h(HostItem.Provider,{value:{project,item,request}},h(gE,{ctx,projectId:project.id,path:item.path,entry:item,onReveal:reveal}));
}
function searchIndex(project,enabled,request){
  const [index,set]=Q.useState({});
  Q.useEffect(()=>{
    if(!enabled)return;
    const abort=new AbortController();set({project,loading:true});
    request("host-index",{project},abort.signal).then(value=>{
      if(!abort.signal.aborted)set({project,data:{entries:value.items.map(row=>({...row,type:row.directory?"dir":"file"}))},truncated:value.truncated});
    }).catch(error=>{if(!abort.signal.aborted)set({project,error:error.message});});
    return ()=>abort.abort();
  },[project,enabled,request]);
  return index.project===project?index:{};
}
function useSearch(project,path,item,request){
  const [query,setQuery]=Q.useState(""),[scope,setScope]=Q.useState("folder"),[kind,setKind]=Q.useState("all"),[cursor,setCursor]=Q.useState(0);
  const active=!!project && !!query.trim(),index=searchIndex(project?.id,active,request);
  const folder=item?.directory?item.path:path.slice(2,-1).join("/");
  const hits=Q.useMemo(()=>rank(query,index,scope==="folder" && folder?folder+"/":"",kind),[query,index,scope,folder,kind]);
  function reset(set,value){set(value);setCursor(0);}
  return {query,scope,kind,cursor,active,folder,index,hits,setCursor,
    queryTo:v=>reset(setQuery,v),scopeTo:v=>reset(setScope,v),kindTo:v=>reset(setKind,v)};
}
function SearchPanel({search,project,actions,reveal,request}){
  const {query,scope,kind,folder,index,hits,cursor}=search;
  const list=index.data?.entries||[];
  const lookup=hit=>list.find(row=>row.path===hit.path);
  return h(xE,{query,scope:folder?scope:"project",kind,folderLabel:folder.split("/").pop(),projectName:project.title,hits,cursor,
    onScope:search.scopeTo,onKind:search.kindTo,onCursor:search.setCursor,loading:index.loading,error:index.error,truncated:index.truncated,
    onReveal:hit=>reveal(lookup(hit)),renderDetail:hit=>h(FileDetails,{project,item:lookup(hit),request,actions,reveal:()=>reveal(lookup(hit))})});
}
function searchKey(e,search,reveal){
  if(e.key==="Enter" && search.hits[search.cursor]){e.preventDefault();e.currentTarget.blur();reveal(search.hits[search.cursor]);return;}
  if(e.key==="Escape"){search.queryTo("");e.currentTarget.blur();return;}
  const delta={ArrowUp:-1,ArrowDown:1}[e.key];
  if(delta){e.preventDefault();search.setCursor(n=>Math.max(0,Math.min(search.hits.length-1,n+delta)));}
}
function Toolbar({nav,projects,project,path,select,trail,search,clearPreview,reveal}){
  const input=Q.useRef(null),labels=[nav.host,projects.items.find(row=>row.to[0]===path[1])?.label,...path.slice(2)];
  const crumbs=path.map((_,i)=>({label:labels[i],depth:i+1}));
  return h(jE,{history:trail,crumbs,onCrumb:crumb=>select(path.slice(0,crumb.depth)),inputRef:input,
    query:search.query,onQuery:q=>{clearPreview();search.queryTo(q);},onSearchKey:e=>searchKey(e,search,reveal),
    placeholder:project?"搜索 "+(search.folder.split("/").pop()||project.title):"选择项目以搜索文件",searchDisabled:!project});
}
