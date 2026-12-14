import {n as react} from "./sciauto-jsx-runtime.js";
import {play} from "./sciauto-tones.js";
import {tr} from "./sciauto-i18n.js";
import * as eventStreamMod from "./sciauto-event-stream.js";
const R=react(),h=R.createElement;
const subscribeEvents=eventStreamMod.subscribeEvents||(()=>()=>{});
const seenKey="sciauto.settled",cursorKey="sciauto.cursor";
function inBackground(){
  return document.hidden||!document.hasFocus();
}
export function deliver(event,settings,navigate,show,request){
  const url="/project/"+event.project+"/chat/"+event.chat;
  const title=tr(event.status==="done"?"任务完成":"任务失败");
  play(settings.sound);
  const background=inBackground();
  if(!background&&location.pathname===url)return;
  const open=()=>{window.focus();navigate(url);};
  show({job:event.job,title,body:event.title,open});
  if(event.native){
    if(settings.notifications){
      const {project,chat,job,status}=event;
      return Promise.resolve(request("system-notification",{project,chat,job,status})).then(result=>{
        if(result?.submitted===false&&result.reason!=="pending"){
          const reason=result.reason==="windows_notifications_disabled"?"Windows 通知已关闭":"Windows 通知未提交";
          show({job,title,body:[event.title,tr(reason)].filter(Boolean).join(" · "),open});
        }
        return result;
      });
    }
    return;
  }
  if(background&&settings.notifications&&globalThis.Notification?.permission==="granted"){
    const note=new Notification(title,{body:event.title,tag:event.chat,silent:true});
    note.onclick=()=>{open();note.close();};
  }
}
function remember(job){
  const seen=JSON.parse(localStorage.getItem(seenKey)||"[]");
  if(seen.includes(job))return false;
  localStorage.setItem(seenKey,JSON.stringify([...seen,job].slice(-50)));
  return true;
}
async function dispatchOnce(event,current,navigate,show,request){
  if(inBackground())await new Promise(resolve=>setTimeout(resolve,300));
  await navigator.locks.request(seenKey,async()=>{
    const settings=current();
    if(!settings||JSON.parse(localStorage.getItem(seenKey)||"[]").includes(event.job))return;
    await deliver(event,settings,navigate,show,request);
    remember(event.job);
  });
}
function readCursor(){
  const stored=sessionStorage.getItem(cursorKey);
  return stored===null?null:Number(stored);
}
export function Completion({request,state,navigate}){
  const latest=R.useRef(state);latest.current=state;
  const [notice,show]=R.useState(null);
  R.useEffect(()=>{
    let active=true,timer,inFlight=false;
    let cursor=readCursor();
    const isHidden=()=>typeof document!=="undefined"&&document.visibilityState==="hidden";
    const arm=()=>{clearTimeout(timer);if(active&&!isHidden())timer=setTimeout(()=>tick(),60000);};
    async function tick(force=false){
      clearTimeout(timer);
      if(!active||inFlight||(!force&&isHidden()))return;
      inFlight=true;
      try{
        const result=await request("completions",{cursor});
        if(!active)return;
        for(const event of result.events)await dispatchOnce(event,()=>active&&latest.current,navigate,show,request);
        if(active){cursor=result.cursor;sessionStorage.setItem(cursorKey,String(cursor));}
      }catch{}
      finally{inFlight=false;arm();}
    }
    const onVis=()=>{if(!isHidden())tick();else clearTimeout(timer);};
    if(typeof document!=="undefined")document.addEventListener("visibilitychange",onVis);
    const unsub=subscribeEvents({topics:["turn","completion","dag"]},()=>tick(true));
    tick(true);
    return ()=>{active=false;clearTimeout(timer);if(typeof document!=="undefined")document.removeEventListener("visibilitychange",onVis);unsub?.();};
  },[request,navigate]);
  R.useEffect(()=>{if(notice){const timer=setTimeout(()=>show(null),7000);return ()=>clearTimeout(timer);}},[notice]);
  return notice&&h("button",{role:"status",className:"fixed bottom-5 right-5 z-50 rounded-xl border bg-popover p-3 text-left shadow-lg",onClick:()=>{notice.open();show(null);}},h("strong",null,notice.title),h("div",null,notice.body));
}

