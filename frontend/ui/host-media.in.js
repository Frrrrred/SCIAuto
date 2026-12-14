import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
const X=react(),Q=jsx(),h=X.createElement;
const types=new Map(Object.entries(/* ORIGINAL_TYPES */));
/* ORIGINAL_EXTENSION */
export function mediaType(path){
  const name=path.slice(path.lastIndexOf("/")+1);
  return types.get(extension(name));
}
export async function loadMedia(request,args,signal,mime){
  const {blob}=await request("host-download",args,signal);
  return {kind:"media",mime,source:blob.slice(0,blob.size,mime)};
}
/* ORIGINAL_URL */
export function MediaPlayer({view,download}){
  const a=Z(view.source),n=view.mime.startsWith("video/");
  const [error,setError]=X.useState(false),failed=()=>setError(true);
  if(error)return h("div",null,h("p",{role:"status"},"此媒体无法在当前浏览器播放"),h(Button,{onClick:()=>download(view.item)},"下载原件"));
  if(!a)return null;
  return /* ORIGINAL_PLAYER */;
}
