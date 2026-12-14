import {n as react} from "./sciauto-jsx-runtime.js";
import {cellAt,rectangle,excerpt} from "./sciauto-alignment-selection.js";
const R=react(),h=R.createElement;

function highlighted(box,g,view){
  const style={position:"absolute",pointerEvents:"none",overflow:"hidden",
    left:g.left,top:g.top,width:Math.max(0,view.width-g.left),height:Math.max(0,view.height-g.top)};
  return h("div",{"aria-hidden":true,style},h("div",{"data-alignment-highlight":true,style:{
    position:"absolute",left:box.left*g.cw-view.left,top:box.top*g.ch-view.top,
    width:(box.right-box.left+1)*g.cw,height:(box.bottom-box.top+1)*g.ch,boxSizing:"border-box",
    outline:"2px solid Highlight",outlineOffset:"-2px",background:"color-mix(in srgb, Highlight 18%, transparent)"}}));
}

function details(box,rows,clear){
  const names=excerpt(rows,box);
  return h("section",{"aria-label":"比对选区",className:"shrink-0 border-t px-3 py-1 text-xs"},
    h("button",{type:"button",onClick:clear,className:"float-right px-2"},"清除选区"),
    h("span",{role:"status"},"行 "+(box.top+1)+"–"+(box.bottom+1)+" · 列 "+(box.left+1)+"–"+(box.right+1)),
    h("pre",{className:"overflow-auto"},names.join("\n")+(box.bottom-box.top>=4?"\n…":"")));
}

function startDrag(event,cell,drag,box,setBox){
  if(event.button!==0||!event.isPrimary)return;
  const at=cell(event);
  if(!at)return;
  event.currentTarget.setPointerCapture(event.pointerId);
  drag.current={id:event.pointerId,at,previous:box};
  setBox(rectangle(at,at));
}

function extendDrag(event,cell,drag,setBox){
  if(drag.current?.id!==event.pointerId)return;
  const at=cell(event);
  if(at)setBox(rectangle(drag.current.at,at));
}

export function useAlignmentSelection(rows,g,view){
  const drag=R.useRef(null),[box,setBox]=R.useState(null);
  function cell(event){
    const node=event.currentTarget,r=node.getBoundingClientRect();
    const viewport={...g,width:node.clientWidth,height:node.clientHeight};
    return cellAt(event.clientX-r.left,event.clientY-r.top,viewport,node.scrollLeft,node.scrollTop);
  }
  const move=event=>extendDrag(event,cell,drag,setBox);
  function stop(event){
    if(drag.current?.id!==event.pointerId)return;
    move(event);
    drag.current=null;
  }
  function cancel(event){
    if(drag.current?.id!==event.pointerId)return;
    setBox(drag.current.previous);
    drag.current=null;
  }
  return {events:{onPointerDown:event=>startDrag(event,cell,drag,box,setBox),onPointerMoveCapture:move,onPointerUp:stop,
    onPointerCancel:cancel,onLostPointerCapture:cancel},
    overlay:box&&highlighted(box,g,view),details:box&&details(box,rows,()=>setBox(null))};
}
