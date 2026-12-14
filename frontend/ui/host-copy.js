import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
const R=react(),h=R.createElement;

export function useCopyClipboard(projectId){
  const [source,setSource]=R.useState(null),[target,setTarget]=R.useState(null);
  R.useEffect(()=>{setSource(null);setTarget(null);},[projectId]);
  const item=source && source.project===projectId?source.item:null;
  return {item,target:target?.project===projectId?target:null,
    mode:source?.mode,
    copy:item=>setSource({project:projectId,item,mode:"copy"}),
    cut:item=>setSource({project:projectId,item,mode:"move"}),
    consumed:()=>{setTarget(null);setSource(null);},
    paste:folder=>setTarget({project:projectId,item,folder}),
    close:()=>setTarget(null)};
}

async function sendCopy(request,target,operation){
  const {intent}=await request("reserve-copy",{project:target.project});
  operation.intent=intent;
  if(operation.cancelled){
    await request("cancel-copy",{project:target.project,intent});
    return "复制已取消";
  }
  const result=await request("copy-member",{...target,intent});
  return "已复制到 "+result.path;
}

function useCopyOperation({target,request,done,close}){
  const current=R.useRef(null);
  const [busy,setBusy]=R.useState(false),[error,fail]=R.useState("");
  async function submit(){
    if(current.current)return;
    const operation={intent:null,cancelled:false};
    current.current=operation;setBusy(true);fail("");
    try{
      done(await sendCopy(request,target,operation));
    }catch(e){
      if(e.message==="复制已取消")done(e.message);
      else fail(e.message);
    }finally{current.current=null;setBusy(false);}
  }
  async function cancel(){
    const operation=current.current;
    if(!operation){close();return;}
    operation.cancelled=true;
    const intent=operation.intent;
    if(!intent)return;
    try{
      const reply=await request("cancel-copy",{project:target.project,intent});
      if(!reply.cancelled && operation===current.current)fail("尚未确认取消，请查看复制结果或再次取消");
    }catch(e){fail(e.message);}
  }
  return {submit,cancel,busy,error};
}

export function CopyForm(props){
  return h(PasteDialog,{...useCopyOperation(props),target:props.target,title:"粘贴到目录",command:"粘贴",progress:"正在复制…"});
}

export function PasteDialog({target,title,command,progress,submit,cancel,busy,error,disableCancel=false,destination}){
  const dialog=R.useRef(null);
  R.useLayoutEffect(()=>{dialog.current.showModal();},[]);
  return h("dialog",{ref:dialog,"aria-label":title,onCancel:e=>{e.preventDefault();cancel();},
    className:"m-auto w-96 max-w-full rounded-xl border bg-background p-4 text-foreground shadow-lg"},
    h("div",{className:"space-y-3"},h("h2",{className:"font-medium"},title),
      h("p",{className:"break-all text-sm"},"来源　"+target.item.path),
      h("p",{className:"break-all text-sm"},"目标　"+(destination??(target.folder.path||"工程根目录"))),
      busy&&h("p",{role:"status"},progress),error&&h("p",{role:"alert",className:"text-sm text-destructive"},error),
      h("div",{className:"flex justify-end gap-2"},
        h(Button,{type:"button",size:"sm",variant:"ghost",onClick:cancel,disabled:disableCancel},"取消"),
        h(Button,{type:"button",size:"sm",onClick:submit,disabled:busy},command))));
}
