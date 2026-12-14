import {n as react} from "./sciauto-jsx-runtime.js";
import {PasteDialog} from "./sciauto-host-copy.js";
const R=react(),h=R.createElement;

export function movedPath(path,before,after){
  if(path===before)return after;
  return path.startsWith(before+"/")?after+path.slice(before.length):path;
}

export function useMoveEvents(project,update){
  const handler=R.useRef(update),channel=R.useRef(null);
  handler.current=update;
  R.useEffect(()=>{
    if(!project)return;
    const bus=new BroadcastChannel("sciauto-host-move-"+project);
    channel.current=bus;bus.onmessage=({data})=>handler.current(data);
    return ()=>{bus.close();channel.current=null;};
  },[project]);
  return (before,after)=>{
    const move={before,after};
    channel.current?.postMessage(move);
    handler.current(move);
  };
}

export function MemberAction({target,request,done,close,operation,...dialog}){
  const lock=R.useRef(false),[busy,setBusy]=R.useState(false),[error,fail]=R.useState("");
  async function submit(){
    if(lock.current)return;
    lock.current=true;setBusy(true);fail("");
    try{
      const result=await request(operation,target);
      done(result);
    }catch(e){fail(e.message);}
    finally{lock.current=false;setBusy(false);}
  }
  return h(PasteDialog,{...dialog,target,busy,error,submit,
    disableCancel:busy,cancel:()=>{if(!lock.current)close();}});
}

export function MoveForm({target,request,done,close}){
  return h(MemberAction,{target,request,close,operation:"move-member",done:result=>done(target.item.path,result.path),
    title:"移动到目录",command:"移动",progress:"正在移动…"});
}
