import {n as react} from "./sciauto-jsx-runtime.js";
import { StudioSelect } from "./studio-primitives.js";
const R=react(),h=R.createElement;
export const isText=path=>/\.(tex|typ|bib|csv|md)$/i.test(path);
const newPackage=(folder,entry)=>({folder,entry,files:{}});
function packageForMain(bundle,path){
  const parts=path.split("/"),entry=parts.pop(),folder=parts.join("/");
  return bundle?.folder===folder&&bundle.entry===entry?bundle:newPackage(folder,entry);
}
function memberName(bundle,path){
  const prefix=bundle.folder?bundle.folder+"/":"";
  if(!path.startsWith(prefix))throw Error("请选择主文稿目录下的文件");
  const name=path.slice(prefix.length);
  if(name===bundle.entry)throw Error("请通过导入主文稿更新主文件");
  return name;
}
export function useFiles(kind){
  const [bundle,put]=R.useState(null),[selected,select]=R.useState("");
  const entry=bundle?.entry||"main."+kind,active=selected||entry;
  function restore(value){put(value||null);select("");}
  function main(path){restore(packageForMain(bundle,path));}
  function add({path,value}){
    const next=bundle||newPackage("",entry),name=memberName(next,path);
    put({...next,files:{...next.files,[name]:value}});select(name);
  }
  function change(value){put({...bundle,files:{...bundle.files,[active]:value}});}
  return {entry,active,bundle,restore,main,add,select,change};
}
export function FileSelect({files,disabled,select}){
  const names=[files.entry,...Object.keys(files.bundle?.files||{}).sort()];
  return h(StudioSelect,{"aria-label":"文稿文件",value:files.active,disabled,onChange:e=>select(e.target.value)},
    names.map(path=>h("option",{key:path,value:path},path)));
}
function textAt(packageInfo,source,fullPath,defaultEntry){
  const bundle=packageInfo||newPackage("",defaultEntry);
  const prefix=bundle.folder?bundle.folder+"/":"";
  if(!fullPath.startsWith(prefix))return "";
  const path=fullPath.slice(prefix.length);
  return path===bundle.entry?source:(bundle.files[path]??"");
}
export function versionText(diff,file,defaultEntry){
  const folder=diff.afterPackage?.folder;
  const path=folder?folder+"/"+file:file;
  return {original:textAt(diff.beforePackage,diff.original,path,defaultEntry),
    modified:textAt(diff.afterPackage,diff.modified,path,defaultEntry)};
}
