import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { makeIntent } from "../api/rpc-client.js";
import { StudioSelect } from "../../ui/studio-primitives.js";

const React=react(), h=React.createElement;
const validId=value=>typeof value==="string" && /^[a-f0-9]{32}$/.test(value);
const runtimes={py:"python3",r:"Rscript"};
function interpreter(path) {
  return runtimes[/\.(py|r)$/i.exec(path)?.[1]?.toLowerCase()];
}

function batchScript(path) {
  if (/[\x00-\x1f]/.test(path)) throw Error("脚本文件名包含控制字符");
  return "cd files\nexec "+interpreter(path)+" './"+path.replaceAll("'","'\\''")+"'";
}

const amount=n=>n>=1073741824?(n/1073741824).toFixed(2)+" GiB":n>=1048576?(n/1048576).toFixed(1)+" MiB":n+" B";

function chooser(label,value,rows,onChange,disabled) {
  return h(StudioSelect,{"aria-label":label,value,disabled,className:"min-w-0 max-w-full rounded-lg border px-2 py-1",
    onChange:e=>onChange(e.target.value)},rows.map(([id,text])=>h("option",{key:id,value:id},text)));
}

function fileList(reply) {
  if (!Array.isArray(reply?.artifacts)) throw Error("未收到文件清单，请重新读取。");
  return reply.artifacts.map(({path})=>{
    if (typeof path!=="string" || /[\\\x00-\x1f]/.test(path) ||
        path.split("/").some(p=>!p || p==="." || p==="..")) throw Error("远程文件路径无效。");
    return path;
  });
}

function resultFile(reply,path) {
  const name=path.split("/").at(-1);
  if (reply.path!==path || reply.name!==name || typeof reply.data!=="string" ||
      !/^[a-f0-9]{64}$/.test(reply.sha256) || /[<>:"|?*]|[. ]$/.test(name))
    throw Error("文件回执不符，请刷新远程文件。");
  const bytes=Uint8Array.from(atob(reply.data),c=>c.charCodeAt(0));
  if (bytes.length!==reply.bytes) throw Error("结果大小与回执不符。");
  return [name,new Blob([bytes],{type:"application/octet-stream"})];
}

function useOperation() {
  const guard=React.useRef({}).current;
  const [progress,set]=React.useState({});
  React.useLayoutEffect(()=>{guard.live=true;return ()=>{guard.live=false;};},[]);
  async function start(label,action) {
    if (!guard.live || guard.busy) return;
    guard.busy=true;
    set({busy:label});
    try {
      const status=await action();
      if (guard.live) set({status});
    } catch(error) {
      if (guard.live) set({error:error.message || "操作未完成，请核对远程文件。"});
    } finally {guard.busy=false;}
  }
  return {...progress,start,guard};
}

function useCopy({host,project,password,request,queue,bindBatch,chat}) {
  const [copy,update]=React.useState(null);
  const [history,setHistory]=React.useState([]);
  const [transfer,setTransfer]=React.useState(null);
  const panel=React.useRef(null);
  const {busy,status,error,start,guard}=useOperation();
  const {alias,version}=host;
  React.useLayoutEffect(()=>()=>bindBatch?.(null),[copy?.snapshot,copy?.script,bindBatch]);
  async function call(op,target={},current=copy) {
    const payload={alias,version,project,op,password:op==="copy-history"?"":password,target};
    if (current) payload.target.snapshot=current.snapshot;
    const reply=await request("ssh-project",payload);
    if (!guard.live) throw Error("已离开当前主机");
    if (current && reply?.remoteId!==current.remoteId) throw Error("远程副本不符，已停止操作。");
    return reply;
  }
  function transmit(task) {
    return start(task.path?"正在取回并校验结果…":"正在检查文件并同步…",async()=>{
      const {snapshot,path}=task;
      guard.pause=false;
      setTransfer(task);
      let result,remoteId=task.remoteId;
      do {
        result=path ? await call("fetch-result",{artifact:path},task) :
          await call("migrate",{snapshot,chunked:true},null);
        if (!validId(result?.remoteId) || (remoteId && result.remoteId!==remoteId))
          throw Error("远程副本不符，请核对同步记录。");
        remoteId=result.remoteId;
        if (result.pending) {
          const {doneBytes,totalBytes}=result;
          if (!Number.isSafeInteger(doneBytes) || !Number.isSafeInteger(totalBytes) ||
              doneBytes<0 || totalBytes<doneBytes) throw Error("传输进度无效");
          setTransfer({snapshot,path,remoteId,doneBytes,totalBytes});
          if (guard.pause) return "已暂停，已校验的数据会保留。";
        }
      } while (result.pending && guard.live);
      if (path) {
        if (result.path!==path || !result.name || !/^[a-f0-9]{64}$/.test(result.sha256))
          throw Error("取回结果回执不完整，请检查工程目录。");
        setTransfer(null);
        const completed=row=>row?.snapshot===snapshot && row.downloads ?
          {...row,downloads:row.downloads.filter(file=>file!==path)}:row;
        update(completed);
        setHistory(rows=>rows.map(completed));
        return "已校验并保存到当前工程 · "+result.name;
      }
      if (!validId(result?.remoteId) || result.source!==project || !result.files || Array.isArray(result.files))
        throw Error("无法确认同步结果，请从历史同步中核对。");
      const files=Object.keys(result.files);
      const scripts=files.filter(interpreter);
      update({remoteId:result.remoteId,snapshot,files,scripts,script:scripts[0],paths:[]});
      setTransfer(null);
      setHistory([]);
      const reused=result.reusedBytes?"复用 "+amount(result.reusedBytes)+"，本次发送 "+amount(result.sentBytes)+"。":"";
      return "已校验 "+files.length+" 个文件。"+reused+(scripts.length?"":"工程中没有 Python 或 R 脚本。");
    });
  }
  async function refresh(current=copy) {
    const listing=await call("list-artifacts",{},current);
    const paths=fileList(listing);
    const large=listing.artifacts.filter(r=>r.bytes>16*1024*1024 && r.path.startsWith("files/")).map(r=>r.path);
    const files=paths.filter(p=>p.startsWith("files/")).map(p=>p.slice(6));
    const scripts=files.filter(interpreter);
    const script=scripts.includes(current.script)?current.script:scripts[0];
    const output=paths.find(p=>p.startsWith("files/") && !current.files?.includes(p.slice(6)) && !interpreter(p));
    const paused=large.find(p=>current.downloads?.includes(p));
    update({...current,scripts,script,paths,large,path:paused||output||paths[0]});
    if (paused) return "已选中上次未取回的文件，可从已校验的位置继续。";
    return paths.length?"已读取 "+paths.length+" 个远程文件。":"远程副本中暂无文件。";
  }
  function previous() {
    return start("正在读取同步记录…",async()=>{
      const {items}=await call("copy-history",{},null);
      if (!Array.isArray(items) || !items.every(row=>validId(row.snapshot)&&validId(row.remoteId) &&
          (row.downloads===undefined || Array.isArray(row.downloads))))
        throw Error("同步记录不完整。");
      setHistory(items);
      return items.length?"选择一次同步，读取服务器上保留的文件。":"本工程在这台主机上还没有同步记录。";
    });
  }
  function run() {
    return start("正在计算，请等待服务器回执…",async()=>{
      const command=[interpreter(copy.script),"./"+copy.script];
      const reply=await call("run-command",{command,timeoutSec:120});
      if (JSON.stringify(reply.command)!==JSON.stringify(command) || !Number.isInteger(reply.exitCode))
        throw Error("无法确认计算结果，请先刷新文件，避免重复提交。");
      const report={...copy,output:[reply.stdout,reply.stderr].filter(Boolean).join("\n").slice(-4000)};
      update(report);
      const message=reply.exitCode===0?"计算完成。":"计算失败，退出码 "+reply.exitCode+"。";
      try {return message+await refresh(report);}
      catch {throw Error(message+"未能读取文件，请刷新文件，无需再次提交。");}
    });
  }
  function retrieve() {
    if (copy.large.includes(copy.path)) return transmit({snapshot:copy.snapshot,remoteId:copy.remoteId,path:copy.path});
    return start("正在取回并校验结果…",async()=>{
      const reply=await call("download-artifact",{artifact:copy.path});
      if (!queue.enqueueExport(...resultFile(reply,copy.path))) throw Error("无法加入下载队列。");
      return "已校验 "+reply.name+"，请在下载记录中查看保存状态。";
    });
  }
  const open=record=>record.pending?transmit(record):start("正在读取远程文件…",()=>refresh(record));
  function schedule() {
    const results=()=>{if (guard.live && !guard.busy) {
      panel.current?.scrollIntoView?.({block:"nearest"});
      open(copy);
    }};
    bindBatch({alias,version,chat,snapshot:copy.snapshot,remoteId:copy.remoteId,script:batchScript(copy.script),results});
  }
  return {busy,status,error,copy,history,previous,run,retrieve,open,panel,transfer,schedule,
    sync:()=>transmit({snapshot:makeIntent()}),pause:()=>{guard.pause=true;},resume:()=>transmit(transfer),
    select:fields=>update({...copy,...fields}),
  };
}

function CopyActions({project,host,...props}) {
  const {busy,status,error,copy,history,sync,previous,run,retrieve,select,open,panel,transfer,pause,resume,schedule}=useCopy({project,host,...props});
  const button=(label,onClick,variant="outline")=>h(Button,{type:"button",size:"sm",variant,disabled:!!busy,onClick},label);
  const row="flex flex-wrap items-center gap-2";
  return h("div",{ref:panel,className:"space-y-2","aria-busy":!!busy},
    h("p",{className:"text-muted-foreground"},
      "同步到 "+host.alias+" 的独立副本，包含工程文件、说明和记忆。只发送缺失的数据块，请先确认可上传。"),
    transfer && h("div",{className:row},
      transfer.totalBytes>0 && h("progress",{"aria-label":"文件传输进度",value:transfer.doneBytes,max:transfer.totalBytes}),
      transfer.totalBytes>0 && h("span",null,amount(transfer.doneBytes)+" / "+amount(transfer.totalBytes)),
      busy ? h(Button,{type:"button",size:"sm",variant:"outline",onClick:pause},"暂停传输"):button("继续传输",resume)),
    h("div",{className:row},button("同步工程",sync),button("历史同步",previous,"ghost"),
      history.length>0 && chooser("选择历史副本",copy?.snapshot||"",[["","选择一次同步"],...history.map((r,i)=>
        [r.snapshot,"第 "+(history.length-i)+" 次 · "+r.remoteId.slice(0,8)+(r.pending?" · 继续同步":r.downloads?.length?" · 继续取回":"")])],id=>{
          if (id) open(history.find(r=>r.snapshot===id));
        },!!busy)),
    copy && h("div",{className:row},
      h("code",{title:"~/sciauto-r3-"+copy.remoteId+"/files"},"副本 "+copy.remoteId.slice(0,8)),
      copy.scripts.length>0 && chooser("远程脚本",copy.script,copy.scripts.map(s=>[s,s]),script=>select({script}),!!busy),
      copy.script && button("提交计算",run,"default"),
      copy.script && props.chat && button("用 Slurm 运行",schedule),
      copy.script && h("span",{className:"text-muted-foreground"},"限 2 分钟，集群任务请使用 Slurm"),
      button("刷新文件",()=>open(copy))),
    copy?.output && h("pre",{className:"max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-lg border p-2"},copy.output),
    copy?.paths.length>0 && h("div",{className:row},
      chooser("远程结果文件",copy.path,copy.paths.map(p=>[p,p]),path=>select({path}),!!busy),
      button(copy.large.includes(copy.path)?(copy.downloads?.includes(copy.path)?"继续取回到工程":"分块取回到工程"):"取回结果",retrieve)),
    (error||busy||status) && h("p",{role:error?"alert":"status",className:error?"sciauto-banner-error":"text-muted-foreground"},error||busy||status));
}

export function RemoteWorkflow({hosts,auth,project,request,queue,chat,bindBatch}) {
  const [chosen,choose]=React.useState("");
  const verified=hosts.filter(r=>auth[r.version]);
  const host=verified.find(r=>r.version===chosen)||verified[0];
  if (!host) return null;
  return h("section",{className:"sciauto-rail-card space-y-2.5","aria-label":"远程计算"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("strong",{className:"text-foreground"},"远程计算 · "+(project.title||"当前工程")),
      verified.length>1 && chooser("远程计算主机",host.version,verified.map(r=>[r.version,r.alias]),choose,false)),
    h(CopyActions,{key:host.version,host,project:project.id,request,queue,chat,bindBatch,password:auth[host.version].password}));
}
