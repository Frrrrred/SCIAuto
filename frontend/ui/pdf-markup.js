import {n as react} from "./sciauto-jsx-runtime.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const btn=(name,act,disabled=false)=>h("button",{type:"button",className:"rounded border px-2 py-1",onClick:act,disabled},name);
const colors={yellow:"黄色",cyan:"青色",green:"绿色",pink:"粉色"};
const clamp=x=>Math.min(1,Math.max(0,x));

function normalized(rect,page){
  return [clamp((rect.left-page.left)/page.width),clamp((rect.top-page.top)/page.height),
    clamp((rect.right-page.left)/page.width),clamp((rect.bottom-page.top)/page.height)];
}

function fragment(range,node){
  const part=document.createRange();part.selectNodeContents(node);
  if(node===range.startContainer)part.setStart(node,range.startOffset);
  if(node===range.endContainer)part.setEnd(node,range.endOffset);
  return part.getClientRects();
}

function selectedBoxes(page,range){
  const bounds=page.getBoundingClientRect(),boxes=[];
  const walker=document.createTreeWalker(page.querySelector(".textLayer"),NodeFilter.SHOW_TEXT);
  while(walker.nextNode()){
    const node=walker.currentNode;
    if(!range.intersectsNode(node)||!node.textContent.trim())continue;
    for(const rect of fragment(range,node))boxes.push(normalized(rect,bounds));
  }
  return boxes.filter(b=>b[2]>b[0]&&b[3]>b[1]);
}

function selectionOnPage(root){
  const selection=window.getSelection();
  if(!selection?.rangeCount||selection.isCollapsed)return null;
  const page=selection.anchorNode.parentElement?.closest(".pdfPage");
  if(!page||!root.contains(page)||!page.contains(selection.focusNode))return null;
  return {page:Number(page.dataset.page)+1,quote:selection.toString().trim(),boxes:selectedBoxes(page,selection.getRangeAt(0))};
}

function dragRect(a,b){
  return {left:Math.min(a.x,b.x),right:Math.max(a.x,b.x),top:Math.min(a.y,b.y),bottom:Math.max(a.y,b.y)};
}

function insidePage(box,bounds){
  return box.left>=bounds.left&&box.top>=bounds.top&&box.right<=bounds.right&&box.bottom<=bounds.bottom;
}

function regionSelection(first,event){
  if(!first)return null;
  const box=dragRect(first,{x:event.clientX,y:event.clientY}),bounds=first.page.getBoundingClientRect();
  if(box.right-box.left<3||box.bottom-box.top<3||!insidePage(box,bounds))return null;
  return {page:Number(first.page.dataset.page)+1,quote:"",boxes:[normalized(box,bounds)]};
}

function regionHandlers(drag,paint,setPicked){
  function start(e){
    const page=e.target.closest(".pdfPage");
    if(!page||e.button!==0)return;
    e.preventDefault();e.stopPropagation();e.currentTarget.setPointerCapture(e.pointerId);
    drag.current={page,x:e.clientX,y:e.clientY};setPicked(null);
  }
  function reset(){drag.current=null;paint(null);}
  function end(e){setPicked(regionSelection(drag.current,e));reset();}
  function move(e){if(drag.current)paint(dragRect(drag.current,{x:e.clientX,y:e.clientY}));}
  return {onPointerDownCapture:start,onPointerMove:move,onPointerUp:end,onPointerCancel:reset};
}

function MarkupCanvas({region,editing,setPicked,children}){
  const area=R.useRef(null),drag=R.useRef(null),[rect,paint]=R.useState(null);
  function capture(){const s=selectionOnPage(area.current);setPicked(s?.boxes.length?s:null);}
  const handlers=region?regionHandlers(drag,paint,setPicked):{onMouseUp:capture,onKeyUp:capture};
  return h("div",{ref:area,className:"min-h-0 flex-1 overflow-hidden border",style:{cursor:region?"crosshair":undefined},...(editing?handlers:{})},
    children,rect&&h("div",{className:"pointer-events-none fixed z-50 border border-amber-600 bg-amber-300/30",
      style:{left:rect.left,top:rect.top,width:rect.right-rect.left,height:rect.bottom-rect.top}}));
}

function SelectionInputs({picked,color,setColor,note,setNote,save,busy,region,toggle}){
  return h("div",{className:"flex flex-wrap items-center gap-2"},
    btn(region?"改为选择文字":"改为框选区域",toggle,busy),
    h("output",{"aria-label":"批注选区"},picked?"第 "+picked.page+" 页 · "+(picked.quote||"框选区域"):(region?"请拖动框选原页区域":"请在 PDF 的同一页选择原文")),
    h("label",null,"高亮颜色 ",h(StudioSelect,{value:color,onChange:e=>setColor(e.target.value),"aria-label":"高亮颜色"},
      Object.entries(colors).map(([id,name])=>h("option",{key:id,value:id},name)))),
    h("input",{"aria-label":"PDF 批注文字",placeholder:"批注文字",maxLength:1500,value:note,onChange:e=>setNote(e.target.value),className:"rounded border px-2"}),
    btn("保存批注副本",save,busy||!picked||!note.trim()));
}

function Versions({rows,open,download,busy}){
  return h("ol",{"aria-label":"PDF 批注执行记录",className:"max-h-28 overflow-auto"},
    rows.map(r=>h("li",{key:r.rev,"data-markup-rev":r.rev,"data-digest":r.digest,className:"break-words"},
      h("span",null,"v"+r.rev+" · 第 "+r.mark.page+" 页 · "+colors[r.mark.color]+" · "+r.mark.note+" · "+r.at+" "),
      btn("打开 v"+r.rev,()=>open(r.rev),busy)," ",btn("下载 v"+r.rev,()=>download(r.rev),busy))));
}

function MarkupStatus({copy,busy,toggle,original}){
  return h("div",{className:"flex items-center gap-2"},btn("PDF 高亮与批注",toggle,busy),
    h("span",{"aria-label":"当前 PDF 版本"},copy?"批注副本 v"+copy.rev:"原件"),
    copy&&btn("返回 PDF 原件",original,busy));
}

export function PdfMarkup({edition,api,run,busy,writable,render,download}){
  const [region,setRegion]=R.useState(false),[active,setActive]=R.useState(false),[rows,setRows]=R.useState([]);
  const [picked,setPicked]=R.useState(null),[color,setColor]=R.useState("yellow"),[note,setNote]=R.useState("");
  const [copy,setCopy]=R.useState(null);
  async function toggle(){
    if(!active){const r=await api("markup-state",edition);setRows(r.versions);}
    setActive(!active);
  }
  async function save(){
    await api("markup-save",{...edition,base:rows.length,mark:{...picked,color,note}});
    setRows((await api("markup-state",edition)).versions);setNote("");setPicked(null);
  }
  const version=rev=>api("markup-open",{...edition,rev});
  const get=async rev=>{const file=await version(rev);download("SCIAuto-"+edition.sha.slice(0,12)+"-v"+rev+".pdf",file.pdf);};
  const editing=active&&writable&&!copy;
  return h(R.Fragment,null,
    h(MarkupStatus,{copy,busy,toggle:()=>run(toggle),original:()=>{setCopy(null);setPicked(null);}}),
    active&&h("section",{"aria-label":"PDF 批注",className:"space-y-1 text-sm"},
      editing&&h(SelectionInputs,{picked,color,setColor,note,setNote,save:()=>run(save),busy,region,toggle:()=>{setRegion(!region);setPicked(null);}}),
      h(Versions,{rows,busy,open:rev=>run(async()=>{setCopy(await version(rev));setPicked(null);}),download:rev=>run(()=>get(rev))})),
    h(MarkupCanvas,{editing,region:editing&&region,setPicked},render(copy)));
}
