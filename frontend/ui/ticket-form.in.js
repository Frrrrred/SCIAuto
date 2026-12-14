import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {a as I,i as L,o as R,r as z,s as B,t as V} from "./dialog-BEGGaoOE.js";
import {a as E,i as ae,n as D,r as oe,t as se} from "./select-D0WNNTAV.js";
import {t as C} from "./sciauto-button-primitive.js";
import {t as W} from "./label-B3Y5Z0Ov.js";
import {t as H} from "./input-B5GuuJkQ.js";
import {t as nt} from "./textarea-f9WIZiKA.js";
import {t as U} from "./spinner-B9rM7y48.js";
import {tr} from "./sciauto-i18n.js";
const Y=react(),X=jsx(),h=Y.createElement,Context=Y.createContext(null);
const templates=/* ORIGINAL_TEMPLATES */;
const Z=key=>templates[key],_t=Object.keys(templates);
const types={usage:"使用问题",feedback:"意见反馈",enterprise:"企业咨询"};
const j=key=>tr(types[key]),AO=()=>tr("新建工单"),yO=()=>tr("发送到本机工单收件箱"),
 Me=()=>tr("类型"),ke=()=>tr("标题"),Ae=()=>tr("问题描述"),F=()=>tr("取消"),xA=()=>tr("提交"),
 bk=()=>tr("简要描述问题"),jk=()=>tr("描述具体问题");
function mt(){return Y.useContext(Context).mutation;}
function le(){return Y.useContext(Context).files;}
function ue(event){return Array.from(event.clipboardData?.files||[]);}
function de({draft}){
  return h("div",{className:"grid gap-1"},draft.attachments.map((f,i)=>h("div",{key:i,className:"flex items-center justify-between text-sm"},
    f.name+" · "+f.size+" B",h(C,{variant:"ghost",onClick:()=>draft.remove(i),"aria-label":tr("移除")+" "+f.name},"×"))),
    draft.error&&h("p",{role:"alert"},draft.error));
}
function me({draft,variant}){
  const input=Y.useRef(null);
  return h(Y.Fragment,null,h("input",{type:"file",hidden:true,multiple:true,ref:input,
    onChange:e=>{draft.add([...e.target.files]);e.target.value="";}}),
    h(C,{variant,onClick:()=>input.current.click()},tr("添加附件")));
}
export function encode(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve({name:file.name,data:reader.result.split(",")[1]});
    reader.onerror=()=>reject(Error(tr("附件读取失败")));
    reader.readAsDataURL(file);
  });
}
export function useFiles(busy){
  const [files,setFiles]=Y.useState([]),[error,fail]=Y.useState("");
  function add(batch){
    if(batch.length+files.length>5||batch.some(f=>f.size>10*1024*1024)){
      fail(tr("最多添加 5 个附件，单件上限 10 MiB"));return;
    }
    fail("");setFiles([...files,...batch]);
  }
  return {attachments:files,uploading:busy,add,remove:i=>setFiles(files.filter((_,n)=>i!==n)),error,fail,
    clear:()=>{setFiles([]);fail("");}};
}
export function ReplyFiles({draft}){
  return h(Y.Fragment,null,h(de,{draft}),h(me,{draft,variant:"outline"}));
}
export function TicketForm({save,close,created}){
  const [busy,lock]=Y.useState(false),files=useFiles(busy);
  const intent=Y.useRef(null);
  if(!intent.current)intent.current=crypto.randomUUID().replaceAll("-","");
  async function mutate(draft,events){
    lock(true);files.fail("");
    try{
      const attachments=await Promise.all(draft.attachments.map(encode));
      const result=await save(intent.current,{...draft,attachments});
      events.onSuccess(result);
    }catch(problem){files.fail(problem.message);}
    finally{lock(false);}
  }
  const state={mutation:{isPending:busy,mutate},files};
  return h(Context.Provider,{value:state},h(Cj,{open:true,onOpenChange:v=>{if(!v&&!busy)close();},onCreated:created}));
}
/* ORIGINAL_FORM */

