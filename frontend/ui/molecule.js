export {structurePreview} from "./sciauto-molecule-input.js";
import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
const R=react(),h=R.createElement;
const Viewer=R.lazy(()=>import("./MoleculeViewer-CmnpWh9h.js").then(module=>({default:module.MoleculeViewer})));

function counts(structure){
  if(!structure)return null;
  return h("p",{role:"status","aria-label":"结构计数",className:"shrink-0 border-b px-3 py-1 text-xs text-muted-foreground"},
    (structure.isAtomic?"原子 ":"结构元素 ")+structure.elementCount+" · 键 "+structure.bondCount);
}

export function Molecule({view}){
  const [source,showSource]=R.useState(false);
  return h("section",{"aria-label":"分子结构预览",className:"flex min-h-0 flex-1 flex-col"},
    typeof view.data==="string"&&h("div",{className:"flex justify-end"},h(Button,{size:"sm",variant:"ghost",onClick:()=>showSource(!source)},source?"查看结构":"查看原文")),
    source?h("pre",{className:"overflow-auto whitespace-pre"},view.data):
      h(R.Suspense,{fallback:h("p",{role:"status"},"正在载入分子查看器")},h(Viewer,{data:view.data,name:view.item.name,sciautoStructureInfo:counts})));
}

