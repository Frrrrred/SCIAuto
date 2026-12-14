import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {TicketForm} from "./sciauto-ticket-form.js";
import {TicketDetail,statusText} from "./sciauto-ticket-thread.js";
import {tr} from "./sciauto-i18n.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;
const R=react(),h=R.createElement;
function action(label,fn,variant="outline",disabled=false){
  return h(Button,{type:"button",variant,onClick:fn,disabled},tr(label));
}
function Desk({project,request}){
  const [rows,setRows]=R.useState([]),[opened,open]=R.useState(null),[form,show]=R.useState(false);
  const [error,fail]=R.useState(""),[busy,lock]=R.useState(false),[filter,select]=R.useState("all");
  const [unconfirmed,unconfirmedIntent]=R.useState(null);
  const latest=R.useRef(0);
  async function load(){
    const sequence=++latest.current;
    const items=await request("ticket-list",{project});
    if(sequence===latest.current)setRows(items);
  }
  R.useEffect(()=>{
    function update(){if(document.visibilityState==="visible")load().catch(e=>fail(e.message));}
    load().catch(e=>fail(e.message));const timer=setInterval(update,10000);
    document.addEventListener("visibilitychange",update);
    return()=>{latest.current++;clearInterval(timer);document.removeEventListener("visibilitychange",update);};
  },[project]);
  async function send(intent){
    lock(true);
    try{
      const receipt=await request("ticket-send",{project,intent});
      await load();unconfirmedIntent(null);fail("");open(receipt.id);return receipt;
    }catch(problem){
      fail(problem.message);unconfirmedIntent(intent);show(false);await load();throw problem;
    }finally{lock(false);}
  }
  async function save(intent,draft){
    await request("ticket-prepare",{project,intent,draft});
    return send(intent);
  }
  const row=rows.find(r=>r.id&&r.id===opened);
  return h("div",{className:"flex flex-col gap-3"},error&&h("p",{role:"alert"},error),
    row?h(TicketDetail,{key:row.id,row,request,project,close:()=>{open(null);load().catch(e=>fail(e.message));},fail}):h(R.Fragment,null,
      h("div",{className:"flex items-center gap-2"},
        h(StudioSelect,{"aria-label":tr("工单状态"),value:filter,onChange:e=>select(e.target.value),className:"w-32 rounded-md border p-1"},
          ["all","open","closed"].map(v=>h("option",{value:v,key:v},v==="all"?tr("全部"):statusText(v)))),
        h("div",{className:"ml-auto"},action("刷新",()=>load().catch(e=>fail(e.message)))),
        action("新建工单",()=>{fail("");show(true);},"default")),
      rows.filter(r=>filter==="all"||r.status===filter).map(r=>h("div",{key:r.intent,className:"flex items-center gap-2 rounded-md border p-2"},
        r.id?action("#"+r.seq+" "+r.title,()=>{fail("");open(r.id);},"ghost"):h("span",null,r.title),
        h("small",null,r.id?statusText(r.status):tr("待投递")),r.unread&&h("span",{className:"rounded-full bg-muted px-2 text-xs"},tr("未读")),
        (!r.id||r.intent===unconfirmed)&&action("重试投递",()=>send(r.intent).catch(()=>{}),"outline",busy))),
      !rows.length&&h("p",{className:"py-5 text-center text-sm text-muted-foreground"},tr("暂无工单"))),
    form&&h(TicketForm,{save,close:()=>show(false),created:id=>{show(false);open(id);}}));
}
export function Tickets({project,projects,request}){
  const [chosen,choose]=R.useState(project||"");
  const key=project||chosen;
  return h(R.Fragment,null,!project&&h(StudioSelect,{"aria-label":tr("工程"),value:chosen,onChange:e=>choose(e.target.value)},
    h("option",{value:""},tr("选择工程")),projects.map(p=>h("option",{key:p.id,value:p.id},p.title))),
    key&&h(Desk,{key,project:key,request}));
}

