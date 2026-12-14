import {n as react} from "./sciauto-jsx-runtime.js";
import {play} from "./sciauto-tones.js";
import {applyLocale,tr} from "./sciauto-i18n.js";
import {downloadFolder} from "./sciauto-downloads.js";
const R=react();
function syncLocale(locale){
  const previous=document.documentElement.lang;
  if(locale)sessionStorage.setItem("sciauto.locale",locale);
  applyLocale(locale);
  if(previous!==document.documentElement.lang)location.reload();
}
async function preparePreference(name,value){
  if(name==="sound")play(value);
  if(name==="notifications"&&value){
    if(!globalThis.Notification||await Notification.requestPermission()!=="granted")throw Error(tr("浏览器已拦截通知权限，请在浏览器设置中允许后再开启"));
  }
}
export function useDesktop(request,channel){
  const [state,set]=R.useState(null),generation=R.useRef(0),migratedLegacy=R.useRef(false),lastFocusAt=R.useRef(0);
  async function refresh(){
    lastFocusAt.current=Date.now();
    const id=++generation.current;
    let [data,folder,tray,startup]=await Promise.all([request("preferences"),downloadFolder(),
      request("tray-status").catch(()=>({available:false,enabled:false})),
      request("login-startup").catch(()=>({status:"unavailable",enabled:false,registered:false}))]);
    let legacyFlag=null;
    try{legacyFlag=globalThis.localStorage?.getItem("sciauto.autoHandoff");}catch{}
    if(!migratedLegacy.current&&data?.version===null&&(legacyFlag==="1"||legacyFlag==="0")){
      migratedLegacy.current=true;
      if(legacyFlag==="1"){
        try{
          data=await request("set-preference",{name:"autoHandoff",value:true,version:null});
          channel?.postMessage?.("preferences");
        }catch{
          data=await request("preferences");
        }
      }
      try{globalThis.localStorage?.setItem("sciauto.autoHandoff",data?.autoHandoff?"1":"0");}catch{}
    }else if(data&&typeof data.autoHandoff==="boolean"){
      try{globalThis.localStorage?.setItem("sciauto.autoHandoff",data.autoHandoff?"1":"0");}catch{}
    }
    if(id===generation.current){set({...data,folder,tray,startup});syncLocale(data.locale);}
  }
  R.useEffect(()=>{
    const read=()=>refresh().catch(()=>{}),onFocus=()=>{if(Date.now()-lastFocusAt.current>=15000)read();},update=e=>{if(e.data==="preferences")read();};
    read();window.addEventListener("focus",onFocus);channel.addEventListener("message",update);
    return ()=>{generation.current++;window.removeEventListener("focus",onFocus);channel.removeEventListener("message",update);};
  },[]);
  async function change(name,value){
    await preparePreference(name,value);
    try{
      if(name==="folder")await downloadFolder(value,state.folder.version);
      else if(name==="startup")await request("set-login-startup",{enabled:value});
      else if(name==="tray")await request("tray-setting",{enabled:value});
      else await request("set-preference",{name,value,version:state.version});
      channel.postMessage("preferences");
    }
    finally{await refresh();}
  }
  return {state,change};
}

