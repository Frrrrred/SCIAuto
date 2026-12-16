import {downloadFile,decodeBase64Bytes} from "./sciauto-downloads.js";
import {n as migrationToast} from "./toast-B5mnXQ4f.js";
import {useRead} from "./sciauto-use-read.js";
import {ConnectorDirectory} from "./sciauto-connectors.js";
import {AgentInstructions} from "./sciauto-agent-instructions.js";
import {SubagentSwimlanesPanel,subscribeLanes} from "./sciauto-subagent-lanes.js";
export { SubagentSwimlanesPanel };
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

/* ORIGINAL_COMPONENTS */

const Ln=()=>"取消", Mn=()=>"删除", zn=()=>"刷新", Jn=()=>"未命名工程", pf=()=>"工程设置";
const uH=()=>"保存到当前 Windows 用户的主机配置。", xH=()=>"保存在当前工程。";
const nG=()=>"选择此作用域中已安装的技能。", rK=()=>"专属服务器随配置保存。";
const mK=()=>"工程配置中的请求头和环境变量使用 ${VARIABLE} 引用。";
const rF=()=>"记录命令与参数。",qF=()=>"记录 HTTP 地址。",TF=()=>"记录 SSE 地址。";
const Lq=({name})=>"确定删除「"+name+"」的配置？", s=cfg=>cfg.command||cfg.url;
const kn=error=>String(error), QB=()=>"授权已变更", VB=()=>"主机离线";
const v1=[{label:wf,items:[{id:"info",label:Ff,icon:projectIcon},{id:"transfer",label:Hy,icon:Jr}]},
          {label:CS,items:[{id:"instructions",label:rw,tag:mw,icon:qr},{id:"memory",label:Ip,tag:qp,icon:cn}]},
          {label:PS,items:[{id:"subagents",label:sz,tag:vz,icon:wt},{id:"mcp",label:()=>"连接器",tag:()=>"MCP",icon:connectorIcon}]}];
const y1=v1.flatMap(group=>group.items);

async function previewDraft(probe,name,config,show){
  const key=JSON.stringify([name,config]);show({key,pending:true,message:"正在探测…"});
  try{const result=await probe(name,config);show({key,message:result.server+" · "+result.tools.join("、")});}
  catch(error){show({key,message:error.message});}
}
export function Connectors({project=null,request}){
  return Z.createElement(ConnectorDirectory,{project,request,form:tQ});
}

function useMigration(project,peer,title,history,close){
  const [isPending,lock]=Z.useState(false),[error,tell]=Z.useState("");
  const attempt=Z.useRef(null);
  async function copy(){
    if(!peer||isPending)return;
    const args={project:project.id,target:peer.id,stamp:peer.stamp,name:title.trim(),history};
    const signature=JSON.stringify(args);
    if(attempt.current?.signature!==signature)attempt.current={signature,intent:crypto.randomUUID().replaceAll("-","")};
    lock(true);tell("");
    try{
      await project.request("migrate-project",{...args,intent:attempt.current.intent});
      migrationToast.add({title:ex(),type:"success"});close();
    }catch(e){tell(e.message);}finally{lock(false);}
  }
  return {isPending,error,copy};
}

const remoteActions=[["migrate","迁移工程"],["run","运行计数任务"],["read","下载远端产物"],
  ["grant","授予工程读取权限"],["reader-read","以读取授权下载"],["revoke","撤销工程读取权限"]];

async function remoteResult(op,value){
  if(op==="migrate")return "已迁移至 "+value.host+" "+value.directory+" · "+Object.keys(value.files).length+" 个文件";
  if(op==="run-command")return Number.isSafeInteger(value.exitCode)?"远端命令已完成 · exit "+value.exitCode:"远端命令已完成 · 退出码未知";
  if(op==="run")return value.result?.statistics?"远端任务已完成 · "+value.result.statistics.rows+" 行 · 总和 "+value.result.statistics.total:"远端任务缺少统计回执";
  if(op==="grant"||op==="revoke")return (value.reader?"读取授权已生效":"读取授权已撤销")+" · "+value.generation;
  const bytes=decodeBase64Bytes(value.data);
  if(!await downloadFile(value.name,new Blob([bytes],{type:"application/octet-stream"})))return "下载失败";
  return "已下载 "+value.name+" · "+value.bytes+" 字节 · SHA-256 "+value.sha256;
}

function SSHCheck({request,row}){
  const [password,setPassword]=Z.useState(""),[answer,show]=Z.useState(""),[receipt,setReceipt]=Z.useState(null),[pending,lock]=Z.useState(false);
  const running=Z.useRef(false);
  const [customCmd,setCustomCmd]=Z.useState(""),[customArtifactPath,setCustomArtifactPath]=Z.useState("");
  const projects=useRead(request,"projects",{}),[project,select]=Z.useState("");
  function clearResult(){setReceipt(null);show("");}
  async function connect(op){
    if(running.current)return;
    running.current=true;lock(true);clearResult();setPassword("");
    try{
      const args={alias:row.alias,version:row.version,password};
      if(op==="identify"){
        const r=await request("ssh-identity",args);show(globalThis.sciautoText("已连接到")+" "+r.host);
      }else{
        const customFile=customArtifactPath.trim();
        const operation=op==="run"&&customCmd.trim()?"run-command":customFile&&op==="read"?"download-artifact":customFile&&op==="reader-read"?"reader-download-artifact":op;
        const targetPayload=operation==="run-command"?{command:customCmd.trim()}:operation.endsWith("download-artifact")?{path:customFile}:undefined;
        const value=await request("ssh-project",{...args,project,op:operation,...(targetPayload?{target:targetPayload}:{})});
        const {data,...summary}=value;setReceipt(summary);show(await remoteResult(operation==="run-command"?operation:op,value));
      }
    }catch(e){show(e.message);}finally{running.current=false;lock(false);}
  }
  const address=row.hostName.includes(":")?"["+row.hostName+"]":row.hostName;
  return Z.createElement("div",{className:"space-y-2"},
    Z.createElement("p",{className:"break-all text-xs text-muted-foreground"},row.user+"@"+address+":"+row.port,row.proxyJump?" · 经 "+row.proxyJump:""),
    Z.createElement("input",{type:"password",autoComplete:"off","aria-label":"本次 SSH 密码",placeholder:"本次 SSH 密码（使用密钥时留空）",value:password,disabled:pending,onChange:e=>setPassword(e.target.value),className:"w-full rounded-md border bg-background px-3 py-2"}),
    Z.createElement("button",{type:"button",disabled:pending,onClick:()=>connect("identify"),className:"rounded-md border px-3 py-1.5 text-sm"},globalThis.sciautoText("连接并核对主机名")),
    Z.createElement(StudioSelect,{"aria-label":"迁移源工程",value:project,disabled:pending,onChange:e=>{select(e.target.value);clearResult();},className:"w-full rounded-md border bg-background py-1"},
      Z.createElement("option",{value:""},"选择要协作的工程"),...(projects.data??[]).filter(p=>!p.title.startsWith(".personal-")).map(p=>Z.createElement("option",{value:p.id,key:p.id},p.title))),
    project&&Z.createElement("div",{className:"grid gap-1.5 sm:grid-cols-2"},
      Z.createElement("input",{"aria-label":"通用远端执行命令",placeholder:"可选：通用远端命令（如 pytest -q 或 python train.py）",value:customCmd,disabled:pending,onChange:e=>{setCustomCmd(e.target.value);clearResult();},className:"rounded-md border bg-background px-2.5 py-1 font-mono text-xs"}),
      Z.createElement("input",{"aria-label":"自定义远端产物路径",placeholder:"可选：任意远端产物相对路径（如 outputs/metrics.json）",value:customArtifactPath,disabled:pending,onChange:e=>{setCustomArtifactPath(e.target.value);clearResult();},className:"rounded-md border bg-background px-2.5 py-1 font-mono text-xs"})),
    project&&Z.createElement("div",{className:"flex flex-wrap gap-2"},remoteActions.map(([op,label])=>
      Z.createElement("button",{type:"button",key:op,"data-remote-action":op,disabled:pending,onClick:()=>connect(op),className:"rounded-md border px-2 py-1 text-sm"},label))),
    receipt&&Z.createElement("details",{},Z.createElement("summary",{},"远端执行回执"),Z.createElement("pre",{"data-remote-receipt":true,className:"whitespace-pre-wrap break-all text-xs"},JSON.stringify(receipt,null,2))),
    answer&&Z.createElement("p",{role:"status","data-ssh-result":true},answer));
}

export function ProjectSettings({project,model,close,section}){
  return Z.createElement(C1,{project:{...project,host:model.nav.host,request:model.request},section,onClose:close});
}

export function Subagents({project=null,request}){
  return Z.createElement("div",{className:"flex flex-col gap-3"},
    Z.createElement(CZ,null,project?"当前工程的子智能体配置。":"当前 Windows 用户在这台主机上的子智能体配置。"),
    project&&Z.createElement(SubagentSwimlanesPanel,{project,request}),
    Z.createElement(Directory,{key:project||"host",project,request}));
}
export { subscribeLanes };

function matches(items,query){
  const needle=query.trim().toLowerCase();
  return items.filter(item=>[item.name,item.description].some(value=>value.toLowerCase().includes(needle)));
}
function Feedback({error}){
  return error?Z.createElement("p",{role:"alert",className:"text-sm text-destructive"},error):null;
}
function Directory({project,request}){
  const [revision,refresh]=Z.useReducer(n=>n+1,0),state=useRead(request,"subagents",{project},revision);
  const [p,m]=Z.useState(""),[h,g]=Z.useState(null),[_,v]=Z.useState(null);
  const [error,fail]=Z.useState(""),[busy,setBusy]=Z.useState(false);
  const lock=Z.useRef(false),e={scope:project?"project":"global"},s=null,c=true;
  const l={...state,isFetching:!!state.isPending,refetch:()=>{fail("");refresh();}};
  const {items:b=[],canWrite=false}=l.data??{};
  const y=canWrite&&!busy,S=matches(b,p);
  const C="py-8 text-center text-[13px] text-muted-foreground";
  const notice=!h&&Z.createElement(Feedback,{error});
  function open(entry){fail("");g(entry);}
  async function change(action,args){
    if(lock.current)return;
    lock.current=true;setBusy(true);fail("");
    try{
      await request(action,{project,...args});
      if(typeof window!=="undefined")window.dispatchEvent(new Event("sciauto-context-updated"));
      g(null);v(null);refresh();
    }catch(problem){fail(problem.message);}
    finally{lock.current=false;setBusy(false);}
  }
  function save(fields){
    const {filename=null,version=null}=h;
    change("save-subagent",{fields,filename,version});
  }
  function remove(){
    const entry=_;v(null);
    change("delete-subagent",{filename:entry.filename,version:entry.version});
  }
  if(state.isPending||state.error)return Z.createElement("section",{"aria-label":"专家档案目录",role:state.error?"alert":"status"},
    state.error?.message||state.error||"正在读取专家档案…",state.error&&Z.createElement("button",{type:"button",onClick:refresh},"重试"));
  /* ORIGINAL_DIRECTORY */
}
