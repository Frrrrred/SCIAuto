import {n as react,t as jsx} from "./sciauto-jsx-runtime.js";
import {useRead} from "./sciauto-use-read.js";
import {DynamicMcpBench} from "./sciauto-dynamic-mcp.js";
import {r as L,t as R} from "./sciauto-button-primitive.js";
import {t as U} from "./HugeiconsIcon-DCG0XTol.js";
import {t as qt} from "./ArrowRight01Icon-CpyfVR64.js";
import {t as sn} from "./Delete02Icon-CsyBlwAn.js";
import {t as En} from "./Search01Icon-uevAzKav.js";
import {t as Tn} from "./Refresh04Icon-Dz62yKRq.js";
import {t as wn} from "./PlusSignIcon-CwG3nxfu.js";
import {t as Cr} from "./spinner-B9rM7y48.js";
import {i as zr,n as Br,t as Hr} from "./input-group-CvADRNpq.js";
import {t as Wr} from "./badge-BQ9sEQhJ.js";
import {a as hr,i as gr,l as _r,n as vr,o as yr,r as br,s as xr,t as Sr} from "./alert-dialog-CCkBhhO-.js";
const Z=react(),Q=jsx(),el=Z.createElement,zn=()=>"刷新",Mn=()=>"删除",Ln=()=>"取消";
/* ORIGINAL_PARTS */

function probeMessage(result){
  const names=result.tools.length?result.tools.join("、"):"未发布工具";
  return [result.server+" "+result.version+" · "+names,result.closeWarning].filter(Boolean).join(" · ");
}
function useProbe(request,project,row){
  const [state,set]=Z.useState(null);
  const current=state?.version===row.version?state:null;
  async function run(){
    set({version:row.version,busy:true,message:"正在读取工具目录…"});
    try{
      const result=await request("probe-connector",{project,name:row.name,version:row.version});
      set({version:row.version,message:probeMessage(result),tools:result.tools});
    }catch(error){set({version:row.version,message:error.message});}
  }
  return {run,busy:!!current?.busy,loaded:!!current,tools:current?.tools||[],message:current?.message||"尚未读取工具目录。"};
}

function CsvSource({request,project,choose}){
  const [path,enter]=Z.useState("");
  const list=useRead(request,"members",{project,path});
  const rows=(list.data?.items||[]).filter(i=>i.directory||i.name.toLowerCase().endsWith(".csv"));
  function select(value){
    const item=rows.find(row=>row.path===value);
    if(item?.directory){enter(item.path);choose(null);}else choose(item);
  }
  return el("div",{className:"flex flex-wrap items-center gap-2"},
    path&&el(R,{onClick:()=>{enter(path.split("/").slice(0,-1).join("/"));choose(null);}},"上一级"),
    el("select",{key:path,"aria-label":"工程 CSV",className:"rounded border px-2 py-1",defaultValue:"",onChange:e=>select(e.target.value)},
      el("option",{value:"",disabled:true},"选择工程 CSV"),rows.map(i=>el("option",{key:i.path,value:i.path},(i.directory?"▸ ":"")+i.name))),
    list.error&&el("span",{role:"alert"},list.error));
}
function ReadOnlyCall({request,project,row}){
  const [item,choose]=Z.useState(null),[column,field]=Z.useState(""),[result,show]=Z.useState(null);
  const [busy,lock]=Z.useState(false),running=Z.useRef(false);
  async function call(){
    if(running.current)return;
    running.current=true;lock(true);show(null);
    try{const value=await request("connector-column",{project,name:row.name,version:row.version,item,column});show({value});}
    catch(error){show({error:error.message});}
    finally{running.current=false;lock(false);}
  }
  return el("fieldset",{disabled:busy,className:"space-y-2 text-sm","aria-label":"只读列统计"},
    el("legend",null,"sciauto_column_summary · 只读列统计"),
    el(CsvSource,{request,project,choose:i=>{choose(i);show(null);}}),
    el("input",{"aria-label":"CSV 列名",placeholder:"CSV 列名",value:column,onChange:e=>{field(e.target.value);show(null);}}),
    el(R,{disabled:!item||!column,onClick:call},busy?"正在调用…":"调用只读工具"),
    result&&el("output",{"aria-label":"调用结果","aria-live":"polite"},result.error||JSON.stringify(result.value)));
}
function summaryOf(config){
  if(config.type==="stdio")return [config.command,...(config.args??[])].join(" ");
  return config.url || "旧配置需要所有者重新登记";
}
function matching(rows,query){
  const needle=query.trim().toLowerCase();
  return rows.filter(row=>[row.name,summaryOf(row.config)].some(value=>value.toLowerCase().includes(needle)));
}

function DialogActions({Form,project,snapshot,selected,save,remove,edit,select,pending,error,request,canProbe}){
  const entry=snapshot&&el(Form,{open:true,existing:snapshot.map(row=>row.name),
    onOpenChange:open=>{if(!open)edit(null);},onSubmit:save,pending,error,
    onProbe:canProbe?(name,config)=>request("preview-connector",{project,entry:{name,config}}):null,
    description:project?"保存在当前工程。支持本地 stdio、回环及受控 HTTPS/内网 MCP，凭据请通过请求头或环境变量引用。":"保存到当前用户的主机配置（支持 stdio、回环及受控 HTTPS/内网 MCP）。"});
  return el(Z.Fragment,null,entry,el(eQ,{name:selected?.name??null,onCancel:()=>select(null),onConfirm:remove}));
}

function useWrite(request,project,done){
  const [error,fail]=Z.useState(""),[pending,lock]=Z.useState(false),busy=Z.useRef(false);
  async function write(action,args){
    if(busy.current)return;
    busy.current=true;lock(true);fail("");
    try{
      await request(action,{project,...args});
      done();
    }catch(problem){fail(problem.message);}
    finally{busy.current=false;lock(false);}
  }
  return {error,fail,pending,write};
}

function writeNotice(error,editing){
  if(!error||editing)return null;
  return el("p",{role:"alert",className:"text-sm text-destructive"},error);
}
export function ConnectorDirectory({project=null,request,form:Form}){
  const [revision,refresh]=Z.useReducer(n=>n+1,0),state=useRead(request,"connectors",{project},revision);
  const [f,p]=Z.useState(""),[selected,select]=Z.useState(null),[snapshot,edit]=Z.useState(null);
  const {error,fail,pending,write}=useWrite(request,project,()=>{edit(null);select(null);refresh();});
  const e={scope:project?"project":"global"},a=null,c=true;
  const l={...state,isFetching:state.isPending,refetch:()=>{fail("");refresh();}};
  const {items:y=[],canWrite=false}=state.data??{},v=canWrite&&!pending,x=matching(y,f);
  const S="py-8 text-center text-[13px] text-muted-foreground";
  const notice=writeNotice(error,snapshot);
  function start(rows){fail("");edit(rows);}

  function save(name,config){
    const current=snapshot.find(row=>row.name===name);
    write("put-connector",{version:current?.version??null,entry:{name,config}});
  }
  function remove(){
    const {name,version}=selected;
    select(null);write("drop-connector",{name,version});
  }
  /* ORIGINAL_DIRECTORY */
       state.data?.cleanupPending && el("button",{disabled:pending,onClick:()=>write("cleanup-connectors",{})},"完成旧 MCP 配置清理"),
       y.length>0 && v && state.data?.canProbe && el(DynamicMcpBench,{project,request,items:y}),
       el(DialogActions,{Form,project,snapshot,selected,save,remove,edit,select,pending,error,request,canProbe:state.data?.canProbe})
     ]});
}
