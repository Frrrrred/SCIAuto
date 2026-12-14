import {n as react} from "./sciauto-jsx-runtime.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
const button=(title,action,disabled=false)=>h("button",{type:"button",className:"rounded border px-2 py-1",disabled,onClick:action},title);
const call=(m,op,args={})=>m.api("document-device",{kind:m.kind,op,args});

export async function saveSource(m,queue){
  const storage="sciauto.document.intent."+m.project.id+"."+m.chat+"."+m.kind;
  const input={base:m.draft.rev,source:m.text,queue,workspace:m.draft.workspace};
  const signature=JSON.stringify(input),prior=JSON.parse(sessionStorage.getItem(storage)||"null");
  const operation=prior?.signature===signature?prior.operation:crypto.randomUUID();
  sessionStorage.setItem(storage,JSON.stringify({signature,operation}));
  const reply=await call(m,"submit",{...input,operation});
  sessionStorage.removeItem(storage);
  if(!reply.accepted){
    m.setConflict(reply);
    throw Error("文稿版本已改变，请核对当前版本和未提交的改稿");
  }
  m.setConflict(null);
  return reply;
}

export function Conflict(m){
  const record=m.conflict;
  if(!record)return null;
  async function rebase(){
    const head=await m.refresh();
    if(head.rev!==record.current.rev||head.workspace?.stamp!==record.current.workspace?.stamp){
      m.setConflict({...record,current:head});
      m.tell("已有更新版本，请重新核对");
      return;
    }
    m.setDraft(head);
    m.setConflict(null);
    m.tell("已保留改稿，可核对后保存");
  }
  return h("section",{"aria-label":"文稿保存冲突","data-operation":record.operation,className:"space-y-1 rounded border p-2"},
    h("strong",null,"保存冲突 · 当前 v"+record.current.rev),
    h("pre",{"aria-label":"未提交的改稿",className:"max-h-20 overflow-auto"},record.proposed),
    h("pre",{"aria-label":"已保存的正文",className:"max-h-20 overflow-auto"},record.current.source),
    button("基于当前版本继续编辑",()=>m.run(rebase),m.busy));
}

function DeviceControls({m,refresh,grant,setGrant,status}){
  const [name,setName]=R.useState(""),[scope,setScope]=R.useState("read");
  async function issue(){
    const issued=await call(m,"grant",{device:name,scope});
    setGrant(issued);await refresh();
  }
  async function revoke(){await call(m,"revoke");setGrant(null);await refresh();}
  return h("div",{className:"space-y-1"},
    h("input",{"aria-label":"文稿设备名称",placeholder:"设备名称",value:name,onChange:e=>setName(e.target.value)}),
    h(StudioSelect,{"aria-label":"文稿设备权限",value:scope,onChange:e=>setScope(e.target.value)},
      h("option",{value:"read"},"只读文稿"),h("option",{value:"edit"},"编辑此文稿")),
    button("授权文稿设备",()=>m.run(issue),!name.trim()||!m.state.rev||m.busy),
    status.active&&button("撤销文稿授权",()=>m.run(revoke),m.busy),
    h("span",{"aria-label":"文稿授权状态"},status.active?status.device+" · "+(status.scope==="edit"?"可编辑":"只读"):"未授权"),
    grant&&status.active&&h("details",null,h("summary",null,"临时文稿连接"),h("output",{"aria-label":"临时文稿连接"},JSON.stringify(grant))));
}

export function DocumentDevices(m){
  const [cursor,page]=R.useState(0);
  const [open,toggle]=R.useState(false),[status,setStatus]=R.useState({}),[events,setEvents]=R.useState([]),
    [grant,setGrant]=R.useState(null),[file,show]=R.useState(null);
  async function refresh(){
    const [value,list]=await Promise.all([call(m,"status"),call(m,"versions",{cursor})]);
    setStatus(value);setEvents(list.events);
  }
  R.useEffect(()=>{if(open)refresh().catch(e=>m.fail(e.message));},[open,m.state.rev,cursor]);
  return h("details",{onToggle:e=>{if(e.target===e.currentTarget)toggle(e.currentTarget.open);}},
    h("summary",{className:"cursor-pointer"},"个人设备编辑"),open&&h("div",{className:"space-y-2"},
      h(DeviceControls,{m,refresh,grant,setGrant,status}),
      button("刷新文稿记录",()=>m.run(refresh),m.busy),
      cursor>0&&button("上一页版本",()=>page(Math.max(0,cursor-100))),
      events.length===100&&button("下一页版本",()=>page(events[99].sequence)),
      h("ol",{"aria-label":"文稿版本记录"},events.map(e=>h("li",{key:e.rev,"data-doc-rev":e.rev,"data-doc-actor":e.actor,"data-doc-device":e.device,"data-doc-operation":e.operation},
        button("v"+e.rev+" · "+(e.device||({owner:"本机",unknown:"历史版本"}[e.actor])),()=>m.run(async()=>show(await call(m,"read",{rev:e.rev}))))))),
      file&&h("pre",{"aria-label":"指定版本正文","data-rev":file.rev,"data-sha":file.sha256,className:"max-h-32 overflow-auto"},file.source)));
}
