import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import PdfViewer from "./sciauto-host-pdf.js";
import {pdfMark} from "./sciauto-public-literature.js";
import {decodeBase64Bytes} from "./sciauto-downloads.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const button=(label,action,disabled=false)=>h(Button,{type:"button",variant:"outline",size:"sm",onClick:action,disabled},label);
const TERMINAL_STATES=new Set(["completed","done","failed","cancelled","stopped"]);

function Artifact({file}){
  const blob=R.useMemo(()=>new Blob([decodeBase64Bytes(file.data)],{type:file.type}),[file]);
  if(file.type==="image/svg+xml")return h("img",{src:"data:image/svg+xml;base64,"+file.data,alt:"任务图件",className:"max-h-72"});
  if(file.type==="application/pdf")return h("div",{"aria-label":"出版原文","data-page":file.mark.page,"data-y":file.mark.y,className:"h-72 w-full overflow-hidden"},
    h(PdfViewer,{source:blob,highlight:file.mark}));
  const value=JSON.parse(new TextDecoder().decode(decodeBase64Bytes(file.data)));
  if(value.passage)return h("article",null,h("strong",null,value.reference),h("blockquote",null,value.passage.text));
  return h("pre",{className:"whitespace-pre-wrap break-all"},JSON.stringify(value,null,2));
}

function Ledger({state,open}){
  return h("ol",{"aria-label":"执行事件"},state.events.map(e=>
    h("li",{key:e.sequence,"data-sequence":e.sequence},h("time",{dateTime:e.at},e.at.slice(11,19))," · "+e.sequence+" "+e.kind,
      e.detail.actor==="device"&&h("span",{"data-device":e.detail.device,"data-operation":e.detail.operation}," · "+e.detail.device+" 接续"),
      Object.entries(e.detail.artifacts||{}).map(([name,version])=>h("button",{key:name,type:"button",className:"ml-2 underline",
        "data-version":version,onClick:()=>open(version,e.detail.artifacts["引文"])},name)))));
}

const control=(label,value,change,items)=>h("label",null,label,h(StudioSelect,{"aria-label":label,value,onChange:e=>change(e.target.value),className:"max-w-full bg-background"},items));
const option=(value,label)=>h("option",{value,key:value},label);

function useActions(){
  const [error,fail]=R.useState(""),busy=R.useRef(false);
  const act=work=>async()=>{
    if(busy.current)return;
    busy.current=true;
    try{fail("");await work();}catch(e){fail(e.message);}finally{busy.current=false;}
  };
  return {error,act};
}

function useChoices(call){
  const [options,set]=R.useState(null),[error,fail]=R.useState("");
  R.useEffect(()=>{
    let live=true;
    call("choices").then(v=>{if(live)set(v);},e=>{if(live)fail(e.message);});
    return ()=>{live=false;};
  },[call]);
  return {options,error};
}

function subscribe(call,task,receive){
  let live=true,stopped=false,timer,delay=800;
  const isHidden=()=>typeof document!=="undefined"&&document.visibilityState==="hidden";
  async function refresh(){
    clearTimeout(timer);
    if(!live||stopped||isHidden())return;
    let done=false;
    try{
      const run=await call("page",{task});
      if(live)receive({run,error:""});
      delay=800;
      done=TERMINAL_STATES.has(String(run?.state||"").toLowerCase());
      if(done)stopped=true;
    }catch(e){if(live)receive(old=>({...old,error:e.message}));delay=Math.min(delay*2,8000);}
    if(live&&!stopped&&!isHidden())timer=setTimeout(refresh,delay);
  }
  const onVis=()=>{if(!isHidden()&&!stopped)refresh();else clearTimeout(timer);};
  if(typeof document!=="undefined")document.addEventListener("visibilitychange",onVis);
  refresh();
  return ()=>{live=false;clearTimeout(timer);if(typeof document!=="undefined")document.removeEventListener("visibilitychange",onVis);};
}

async function openArtifact(call,task,version,citationVersion){
  const file=await call("open",{task,version});
  if(file.type==="application/pdf"){
    const note=await call("open",{task,version:citationVersion});
    const passage=JSON.parse(new TextDecoder().decode(decodeBase64Bytes(note.data))).passage;
    file.mark=await pdfMark(file.data,passage);
    if(!file.mark)throw Error("无法在此版 PDF 中定位引文");
  }
  return file;
}

function Device({call,task,act}){
  const [device,name]=R.useState(""),[grant,issued]=R.useState(null);
  const [scope,setScope]=R.useState("read");
  return h("div",null,h("input",{"aria-label":"接续设备",placeholder:"设备名称",value:device,onChange:e=>name(e.target.value)}),
    control("设备权限",scope,setScope,[option("read","只读回放"),option("resume","接续此任务")]),
    button("授权设备",act(async()=>issued(await call("grant",{task,device,scope}))),!device.trim()),
    button("撤销设备授权",act(async()=>{await call("revoke",{task});issued(null);})),
    grant&&h("details",null,h("summary",null,"临时连接信息"),h("output",{"aria-label":"临时连接信息"},JSON.stringify(grant))));
}

function Playback({task,call,act,role}){
  const [state,receive]=R.useState({run:null,error:""}),[file,show]=R.useState(null);
  R.useEffect(()=>subscribe(call,task,receive),[task,call]);
  const open=(v,c)=>act(async()=>show(await openArtifact(call,task,v,c)))();
  const run=state.run;
  return h(R.Fragment,null,state.error&&h("p",{role:"alert"},state.error),
    run&&h("p",{"data-task-state":run.state},run.state),run&&h(Ledger,{state:run,open}),
    run?.state==="paused"&&button("继续核对产物",act(()=>call("resume",{task})),role==="reader"),
    role==="owner"&&h(Device,{call,task,act}),
    file&&h("div",{"data-open-version":file.version},button("关闭产物",()=>show(null)),h(Artifact,{file})));
}

async function submit(call,key,inputs){
  const signature=JSON.stringify(inputs),pending=JSON.parse(sessionStorage.getItem(key)||"null");
  const id=pending?.signature===signature?pending.id:crypto.randomUUID();
  sessionStorage.setItem(key,JSON.stringify({signature,id}));
  const result=await call("start",{...inputs,intent:id});
  sessionStorage.removeItem(key);
  return result.task;
}

function Inputs({options,writable,call,storageKey,started,act}){
  const [citation,cite]=R.useState(options.citations[0]?.id||"");
  const [version,pick]=R.useState(options.panels[0]?.version||"");
  const [afterExit,delay]=R.useState(false);
  async function start(){
    const {image}=options.panels.find(p=>p.version===version);
    started(await submit(call,storageKey,{citation,image,version,afterExit}));
  }
  return h(R.Fragment,null,
    control("工程引文",citation,cite,options.citations.map(c=>option(c.id,c.claim))),
    control("图件版本",version,pick,options.panels.map(p=>option(p.version,p.prompt+" · "+p.version.slice(0,10)))),
    h("label",null,h("input",{type:"checkbox",checked:afterExit,onChange:e=>delay(e.target.checked)}),"源端退出后重算图件"),
    button("启动工作节点",act(start),!citation||!version||!writable));
}

function Workspace({options,session,call,role}){
  const {act,error}=useActions(),[tasks,setTasks]=R.useState(options.tasks);
  const [task,choose]=R.useState(options.tasks[0]?.id||"");
  function started(id){
    setTasks(old=>[{id},...old.filter(t=>t.id!==id)]);
    choose(id);
  }
  return h("section",{className:"max-h-[55vh] space-y-2 overflow-auto rounded border p-3 text-sm"},
    h(Inputs,{options,writable:role!=="reader",call,storageKey:"sciauto.replay."+session.project+"."+session.id,started,act}),
    task&&control("任务记录",task,choose,tasks.map(t=>option(t.id,t.id))),
    task&&h(Playback,{key:task,task,call,act,role}),error&&h("p",{role:"alert"},error));
}

function Desk({session,request,role}){
  const call=R.useCallback((op,args={})=>request("replay-task",{project:session.project,chat:session.id,op,args}),[session.project,session.id,request]);
  const {options,error}=useChoices(call);
  if(!options)return h("p",{role:"status"},error||"正在读取会话…");
  return h(Workspace,{options,session,call,role});
}
export function Replay(props){
  const [open,set]=R.useState(false);
  return h("details",{onToggle:e=>set(e.currentTarget.open)},h("summary",{className:"cursor-pointer text-sm text-muted-foreground"},"接续与回放"),open&&h(Desk,props));
}
