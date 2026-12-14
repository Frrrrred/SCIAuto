import {n as react} from "./sciauto-jsx-runtime.js";
import {toggleBranch} from "./sciauto-tree-folding.js";
const R=react(),h=R.createElement;

export function useTreeFolds(){
  const [folds,setFolds]=R.useState(()=>new Set());
  return [folds,node=>setFolds(current=>toggleBranch(current,node))];
}

function keyToggle(event,activate){
  if(event.key!=="Enter"&&event.key!==" ")return;
  event.preventDefault();
  activate();
}

function branchText(node,index){
  return node.name||node.support||"分支 "+(index+1);
}

export function branchMarker(index,node,x,y,showLabel,collapsed,toggle){
  const name=branchText(node,index),action=(collapsed?"展开 ":"折叠 ")+name;
  const activate=()=>toggle(node);
  const length=node.length===null?"":" · 枝长 "+node.length;
  return h("g",{key:index,role:"button",tabIndex:0,"aria-expanded":!collapsed,"aria-label":action,
      style:{cursor:"pointer"},onClick:activate,onKeyDown:e=>keyToggle(e,activate)},
    h("title",null,action+length),
    h("circle",{cx:x,cy:y,r:7,fill:"transparent"}),
    h("circle",{cx:x,cy:y,r:3.5,stroke:"currentColor",fill:collapsed?"currentColor":"var(--background, Canvas)"}),
    collapsed?h("text",{x:x+8,y,dominantBaseline:"middle",fontSize:12,fill:"currentColor"},name+"（已折叠）"):
      showLabel&&h("text",{x:x-3,y:y-3,textAnchor:"end",fontSize:10,className:"fill-muted-foreground"},node.support||node.name));
}
