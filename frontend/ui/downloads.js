import {n as toast} from "./toast-B5mnXQ4f.js";

export function decodeBase64Bytes(b64){
  if(typeof Uint8Array.fromBase64==="function")return Uint8Array.fromBase64(b64);
  const bin=atob(b64),len=bin.length,out=new Uint8Array(len);
  for(let i=0;i<len;i++)out[i]=bin.charCodeAt(i);
  return out;
}

async function desktopPost(action,body,headers,signal){
  const response=await fetch("/local/"+action,{method:"POST",body,signal,cache:"no-store",
    headers:{...headers,Authorization:"Bearer "+(sessionStorage.getItem("sciauto.window")||"")}});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||"保存下载失败");
  return result;
}
export function downloadFolder(op="read",version=null,signal){
  return desktopPost("download-folder",JSON.stringify({op,version}),{"Content-Type":"application/json"},signal);
}
function browserDownload(name,blob){
  const url=URL.createObjectURL(blob),link=document.createElement("a");
  link.href=url;link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
export async function downloadFile(name,blob,signal){
  try{
    const state=await downloadFolder("read",null,signal);
    if(!state.path){
      browserDownload(name,blob);
    }else{
      const saved=await desktopPost("save-download",blob,{"Content-Type":"application/octet-stream",
        "X-SCIAuto-Name":encodeURIComponent(name),"X-SCIAuto-Folder":state.version},signal);
      toast.add({title:"已保存 "+saved.name,description:state.path,type:"success"});
    }
    return true;
  }catch(error){
    if(!signal?.aborted)toast.add({title:"下载失败",description:error.message,type:"error"});
    return false;
  }
}
export function downloadClick(event,name,blob){
  event.preventDefault();
  return downloadFile(name,blob);
}
