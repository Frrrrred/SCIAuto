import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {t as Textarea} from "./textarea-f9WIZiKA.js";
import {ReplyFiles,useFiles,encode} from "./sciauto-ticket-form.js";
import {downloadFile,decodeBase64Bytes} from "./sciauto-downloads.js";
import {tr} from "./sciauto-i18n.js";
const R=react(),h=R.createElement;
export const statusText=value=>tr(value==="closed"?"已关闭":"进行中");
function Parts({files,fetchFile,fail}){
  async function open(index){
    try{
      const file=await fetchFile(index);
      const bytes=decodeBase64Bytes(file.data);
      await downloadFile(file.name,new Blob([bytes]));
    }catch(error){fail(error.message);}
  }
  return files.map((f,i)=>h(Button,{key:i,variant:"outline",onClick:()=>open(i)},f.name+" · "+f.size+" B"));
}
function ReplyBox({send,status,onSent}){
  const [body,edit]=R.useState(""),[busy,lock]=R.useState(false),draft=useFiles(busy),intent=R.useRef(null);
  async function submit(){
    lock(true);draft.fail("");
    try{
      intent.current??=crypto.randomUUID().replaceAll("-","");
      await send(intent.current,body,await Promise.all(draft.attachments.map(encode)));
      intent.current=null;edit("");draft.clear();await onSent();
    }catch(e){draft.fail(e.message);}finally{lock(false);}
  }
  return h("fieldset",{disabled:busy,className:"flex shrink-0 flex-col gap-2 border-t py-3"},
    status==="closed"&&h("p",{className:"text-xs text-muted-foreground"},tr("该工单已关闭，发送回复会重新开启它")),
    h(Textarea,{"aria-label":tr("工单回复"),rows:2,maxLength:10000,value:body,placeholder:tr("写下你的回复"),
      onChange:e=>edit(e.target.value),onPaste:e=>{const files=[...e.clipboardData.files];if(files.length){e.preventDefault();draft.add(files);}}}),
    h(ReplyFiles,{draft}),h(Button,{disabled:busy||(!body.trim()&&!draft.attachments.length),onClick:submit},tr("发送回复")));
}
function useThread(request,project,receipt,fail){
  const [detail,set]=R.useState(null),sequence=R.useRef(0),active=R.useRef(true),marked=R.useRef("");
  async function load(){
    const serial=++sequence.current;
    const value=await request("ticket-thread",{project,receipt});
    if(active.current&&serial===sequence.current)set(value);
  }
  R.useEffect(()=>{
    active.current=true;
    function update(){if(document.visibilityState==="visible")load().catch(e=>fail(e.message));}
    update();const timer=setInterval(update,10000);document.addEventListener("visibilitychange",update);
    return ()=>{active.current=false;sequence.current++;clearInterval(timer);document.removeEventListener("visibilitychange",update);};
  },[project,receipt]);
  // Mark the last message actually rendered. A newer concurrent reply remains unread.
  R.useEffect(()=>{
    if(!detail||document.visibilityState!=="visible")return;
    const last=detail.messages.at(-1)?.id;
    if(!last||marked.current===last)return;
    request("ticket-seen",{project,receipt,last}).then(()=>{if(active.current)marked.current=last;}).catch(e=>{if(active.current)fail(e.message);});
  },[detail]);
  return [detail,load];
}
function Message({entry,fetchFile,fail}){
  const admin=entry.role==="admin";
  return h("div",{"data-message-id":entry.id,"data-author":entry.role,className:admin?"flex flex-col items-start gap-1":"flex flex-col items-end gap-1"},
    admin&&h("small",null,"SCIAuto "+tr("支持")),h("p",{className:"whitespace-pre-wrap rounded-md bg-muted px-3 py-2"},entry.content),
    h(Parts,{files:entry.attachments,fetchFile:i=>fetchFile(entry.id,i),fail}),
    h("time",{dateTime:entry.created,className:"text-xs text-muted-foreground"},new Date(entry.created).toLocaleString()));
}
export function TicketDetail({row,request,project,close,fail}){
  const receipt=row.id,args={project,receipt},[detail,load]=useThread(request,project,receipt,fail);
  const status=detail?.status||row.status;
  return h("article",{className:"grid max-h-[70vh] gap-3 overflow-y-auto"},
    h(Button,{variant:"ghost",onClick:close},tr("返回工单")),
    h("h4",{className:"font-medium"},"#"+row.seq+" "+row.title),h("p",{"data-ticket-status":status},statusText(status)),
    h("div",{className:"flex flex-col items-end gap-1"},h("p",{className:"whitespace-pre-wrap"},row.content),
      h(Parts,{files:row.attachments,fetchFile:index=>request("ticket-file",{...args,index}),fail})),
    detail?.messages.map(entry=>h(Message,{key:entry.id,entry,fail,fetchFile:(reply,index)=>request("ticket-reply-file",{...args,reply,index})})),
    detail&&h(ReplyBox,{status,send:(intent,content,attachments)=>request("ticket-reply",{...args,intent,content,attachments}),onSent:load}));
}

