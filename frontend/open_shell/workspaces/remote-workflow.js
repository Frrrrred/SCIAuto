import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { makeIntent } from "../api/rpc-client.js";
import { StudioSelect } from "../../ui/studio-primitives.js";
import { commandState, listingConflict, outputLabels, outputPlan, outputReport, recordedSha, settledBatch, validId, waitingCheckpoint } from "./remote-receipts.js";

const React=react(), h=React.createElement;
const runtimes={py:"python3",r:"Rscript"};
function interpreter(path) {
  return runtimes[/\.(py|r)$/i.exec(path)?.[1]?.toLowerCase()];
}

const amount=n=>n>=1073741824?(n/1073741824).toFixed(2)+" GiB":n>=1048576?(n/1048576).toFixed(1)+" MiB":n+" B";
const byteCount=n=>Number.isSafeInteger(n)&&n>=0;

function Storage({info,clear,cancel,button}) {
  const [confirm,ask]=React.useState(false);
  return h("div",{className:"space-y-2 rounded-xl border p-2.5 text-xs"},
    h("p",null,"当前副本文件 "+amount(info.snapshotBytes)+" · 工程共享缓存 "+amount(info.cacheBytes)),
    h("p",{className:"text-muted-foreground"},"清理只移除这台主机上本工程的传输缓存。保留所有副本、断点和计算结果，下次同步需重发数据。"),
    h("div",{className:"flex flex-wrap items-center gap-2"},
      confirm?button("确认清理缓存",clear,"destructive"):info.cacheBytes>0 && button("清理传输缓存",()=>ask(true)),
      button(confirm?"保留缓存":"收起",confirm?()=>ask(false):cancel,"ghost")));
}

function checkProgress(info) {
  if (!info || !byteCount(info.completed) || !(info.total===null && info.completed===0 ||
      byteCount(info.total) && info.total>=info.completed && info.total>0)) throw Error("未能核对批次进度。");
  if (info.finished && info.completed!==info.total) throw Error("批次进度与结束回执不符。");
}

// Only a workstation receipt, or an untouched batch, may enter the execution path.
function archivedBatch(info) {
  if (info.mode==="workstation") return false;
  return Boolean(info.mode || info.attempt || info.available || info.completed);
}

function checkpointText(info) {
  checkProgress(info);
  if (info.running) return "原计算仍在运行，请稍后查看进度。";
  if (info.reason) return info.reason;
  if (info.completed===info.total)
    return info.finished && info.exitCode===0 ? "分批脚本已结束，退出码 0。" : "批次已保存，请核对脚本结束回执和最终输出。";
  if (info.attempt && !info.available) return "没有可继续的断点，请核对已有输出。";
  if (info.available) return "已保存 "+info.completed+" / "+info.total+" 批，可从第 "+(info.completed+1)+" 批继续。";
  return "请使用含 sci_run_batches 的脚本，计算结束前请勿写入其他文件。";
}

function canStart(info) {
  if (!info) return true;
  if (info.running || info.finished || info.reason) return false;
  return info.available ? validId(info.attempt) && info.completed<info.total :
    info.attempt===null && info.total===null && info.completed===0;
}

const plainTimeout=120, batchTimeout=3600;
const awaitingReceipt="已发起计算，请等待服务器回执…";
function scriptPlan(copy) {
  const command=[interpreter(copy.script),"./"+copy.script];
  return {command,timeoutSec:copy.checkpoint?batchTimeout:plainTimeout};
}

function commandText(state,busy) {
  const label="普通脚本 · 尝试 "+(state.attempt||"编号缺失");
  if (state.state==="unknown" && busy===awaitingReceipt) return label;
  if (state.conflict) return label+" · 回执已变化，请重新读取副本核对其他窗口的操作。";
  if (state.state==="finished") return label+" · 脚本已结束，退出码 "+state.exitCode+"。";
  return label+" · 状态未知。请刷新文件核对回执，暂不重复提交。仍无法确认时，请人工核对远端进程和结果，确认已停止后另建副本。";
}

function planText(copy) {
  const {command,timeoutSec}=scriptPlan(copy);
  return command.join(" ")+" · 限时 "+timeoutSec+" 秒"+
    (!copy.checkpoint && command[0]==="python3"?" · 无 python3 时使用远端工作站的 Python":"");
}

function chooser(label,value,rows,onChange,disabled) {
  return h(StudioSelect,{"aria-label":label,value,disabled,className:"min-w-0 max-w-full rounded-lg border px-2 py-1",
    onChange:e=>onChange(e.target.value)},rows.map(([id,text])=>h("option",{key:id,value:id},text)));
}

function OutputDeclaration({copy,select,busy,plan}) {
  if (plan.frozen) return h("div",{className:"w-full space-y-1","aria-label":"预期输出"},
    "续算沿用断点保存的输出检查",
    plan.outputs.map(file=>h("p",{key:file.path,className:"break-all font-mono text-[11px]"},
      file.path+" · "+(file.check==="json"?"JSON":"非空"))));
  return h("div",{className:"w-full space-y-1.5"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("span",null,"预期输出（可选）"),
      chooser("输出检查方式",copy.check||"auto",[["auto","自动 · JSON 或非空"],["nonempty","非空文件"],["json","JSON 格式"]],
        check=>select({check}),!!busy),
      h("span",{className:"text-muted-foreground"},"每行一个相对路径，最多 16 个。自动检查 .json 格式（≤4 MiB），其余检查非空。")),
    h("textarea",{"aria-label":"预期输出",className:"block w-full rounded-lg border bg-transparent px-2 py-1 font-mono text-xs",
      rows:2,value:copy.declaration||"",disabled:!!busy,placeholder:"results/metrics.json",onChange:e=>select({declaration:e.target.value})}),
    plan.error && h("p",{role:"alert",className:"text-destructive"},plan.error));
}

function OutputEvidence({message,proof,changed}) {
  return h("div",{"aria-label":"输出核验",className:"space-y-1 break-all text-xs"},
    h("p",{role:"status"},changed?"当前文件与该次回执不符，原核验仅对应当时版本。":message),
    proof && h("p",{className:"font-mono text-[11px] text-muted-foreground"},
      proof.host+" · "+proof.cwd+" · "+proof.script),
    proof?.outputs.map(file=>h("p",{key:file.path,className:"font-mono text-[11px]"},
      file.path+" · "+outputLabels[file.state]+" · "+(file.check==="json"?"JSON":"非空"),
      byteCount(file.bytes) && " · "+amount(file.bytes),
      typeof file.sha256==="string" && h("span",{title:"SHA-256 "+file.sha256}," · "+file.sha256.slice(0,12)))));
}

function pendingReceipt(run) {
  return !run || run.state==="unknown" || !Number.isInteger(run.exitCode);
}

function OutputReport({copy,hostname}) {
  const run=copy.checkpoint || copy.commandStatus;
  if (!run && copy.historical) return h("p",{className:"text-muted-foreground"},"未找到执行回执，历史文件未核验。");
  if (pendingReceipt(run)) return null;
  if (copy.checkpoint && !settledBatch(run)) return h("p",{className:"text-muted-foreground"},"批次回执不完整，结果未核验。");
  const report=outputReport(run,copy.remoteId,hostname);
  const changed=copy.changedOutput===run.attempt || listingConflict(report.proof,copy.sizes);
  return h(OutputEvidence,{...report,changed});
}

function fileList(reply) {
  if (!Array.isArray(reply?.artifacts)) throw Error("未收到文件清单，请重新读取。");
  return reply.artifacts.map(({path})=>{
    if (typeof path!=="string" || /[\\\x00-\x1f]/.test(path) ||
        path.split("/").some(p=>!p || p==="." || p==="..")) throw Error("远程文件路径无效。");
    return path;
  });
}

const differentVersion="远程文件与本轮核验的结果版本不一致，未取回。";
function versionMismatch(message) {
  return message===differentVersion || /与本轮核验摘要不一致|远端下载内容摘要不一致|远程结果已改变/.test(message);
}

async function resultFile(reply,path,expectedSha256) {
  const name=path.split("/").at(-1);
  if (reply.path!==path || reply.name!==name || typeof reply.data!=="string" ||
      !/^[a-f0-9]{64}$/.test(reply.sha256) || /[<>:"|?*]|[. ]$/.test(name))
    throw Error("文件回执不符，请刷新远程文件。");
  const bytes=Uint8Array.from(atob(reply.data),c=>c.charCodeAt(0));
  if (bytes.length!==reply.bytes) throw Error("结果大小与回执不符。");
  if (expectedSha256) {
    const hash=new Uint8Array(await crypto.subtle.digest("SHA-256",bytes));
    const actual=Array.from(hash,byte=>byte.toString(16).padStart(2,"0")).join("");
    if (actual!==expectedSha256) throw Error(differentVersion);
  }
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

const rejected="预检未通过，脚本未启动。请检查同步输入、输出路径和主机身份。";
function useCopy({host,hostname,project,password,request,queue}) {
  const [copy,update]=React.useState(null);
  const [history,setHistory]=React.useState([]);
  const [transfer,setTransfer]=React.useState(null);
  const {busy,status,error,start,guard}=useOperation();
  const {alias,version}=host;
  React.useLayoutEffect(()=>{guard.copy=copy;},[copy,guard]);
  async function call(op,target={},current=copy) {
    const payload={alias,version,project,op,password:op==="copy-history"?"":password,target};
    if (current) payload.target.snapshot=current.snapshot;
    const reply=await request("ssh-project",payload);
    if (!guard.live) throw Error("已离开当前主机");
    if (current && reply?.remoteId!==current.remoteId) throw Error("远程副本不符，已停止操作。");
    return reply;
  }
  function finishDownload({snapshot,path}) {
    setTransfer(null);
    const completed=row=>row?.snapshot===snapshot && row.downloads ?
      {...row,downloads:row.downloads.filter(file=>file!==path)}:row;
    update(completed);
    setHistory(rows=>rows.map(completed));
  }
  function handleDownloadError(error,task) {
    if (!guard.live) throw error;
    if (/旧版下载进度已失效|本次下载已停止|远程结果已改变/.test(error.message)) finishDownload(task);
    if (!versionMismatch(error.message)) throw error;
    setTransfer(null);
    update(old=>old?.snapshot===task.snapshot?{...old,changedOutput:task.attempt}:old);
    throw Error("当前文件与本次核验回执的摘要不符，请核对文件版本。");
  }
  async function fetchOutput(op,task) {
    const {path,expectedSha256}=task;
    const target={artifact:path,...(expectedSha256 && {expectedSha256})};
    try {
      const result=await call(op,target,task);
      if (expectedSha256 && !result.pending && result.sha256!==expectedSha256) throw Error(differentVersion);
      if (op==="download-artifact") return await resultFile(result,path,expectedSha256);
      return result;
    } catch(error) {
      handleDownloadError(error,task);
    }
  }
  function transmit(task) {
    if (guard.retired?.has(task.snapshot)) return;
    return start(task.path?"正在取回并校验结果…":"正在检查文件并同步…",async()=>{
      const {snapshot,path}=task;
      guard.pause=false;
      setTransfer(task);
      let result,remoteId=task.remoteId;
      do {
        result=path ? await fetchOutput("fetch-result",task) : await migrate(snapshot,remoteId);
        if (!validId(result?.remoteId) || (remoteId && result.remoteId!==remoteId))
          throw Error("远程副本不符，请核对同步记录。");
        remoteId=result.remoteId;
        if (result.pending) {
          const {doneBytes,totalBytes}=result;
          if (!Number.isSafeInteger(doneBytes) || !Number.isSafeInteger(totalBytes) ||
              doneBytes<0 || totalBytes<doneBytes) throw Error("传输进度无效");
          setTransfer({...task,remoteId,doneBytes,totalBytes});
          if (guard.pause) return "已暂停，已校验的数据会保留。";
        }
      } while (result.pending && guard.live);
      if (path) {
        if (result.path!==path || !result.name || !/^[a-f0-9]{64}$/.test(result.sha256))
          throw Error("取回结果回执不完整，请检查工程目录。");
        finishDownload(task);
        return "已校验并保存到当前工程 · "+result.name;
      }
      if (!validId(result?.remoteId) || result.source!==project || !result.files || Array.isArray(result.files))
        throw Error("无法确认同步结果，请从历史同步中核对。");
      const files=Object.keys(result.files);
      const scripts=files.filter(interpreter);
      update({remoteId:result.remoteId,snapshot,files,scripts,script:scripts[0],paths:[],archived:result.archived===true});
      setTransfer(null);
      setHistory([]);
      const reused=result.reusedBytes?"复用 "+amount(result.reusedBytes)+"，本次发送 "+amount(result.sentBytes)+"。":"";
      return "已校验 "+files.length+" 个文件。"+reused+(scripts.length?"":"工程中没有 Python 或 R 脚本。");
    });
  }
  function retire(snapshot) {
    (guard.retired ??= new Set()).add(snapshot);
    setTransfer(old=>old?.snapshot===snapshot?null:old);
    update(old=>old?.snapshot===snapshot?null:old);
    setHistory(rows=>rows.map(row=>row.snapshot===snapshot?{...row,invalidated:true,pending:false}:row));
  }
  async function migrate(snapshot,remoteId) {
    try {
      const result=await call("migrate",{snapshot,chunked:true,...(remoteId && {expectedRemoteId:remoteId})},null);
      if (result?.invalidated) throw Error("主机身份已变化，旧同步已终止，请新建同步。");
      return result;
    } catch(error) {
      if (guard.live && /旧同步已终止|远端身份不符|已绑定其他主机/.test(error.message)) {
        retire(snapshot);
        throw Error(error.message+"。本地续传已终止，未清理远端数据。");
      }
      throw error;
    }
  }
  async function refresh(current=copy) {
    const listing=await call("list-artifacts",{},current);
    const paths=fileList(listing);
    const large=listing.artifacts.filter(r=>r.bytes>16*1024*1024 && r.path.startsWith("files/")).map(r=>r.path);
    const files=paths.filter(p=>p.startsWith("files/")).map(p=>p.slice(6));
    const scripts=files.filter(interpreter);
    const notStarted=validId(listing.rejectedAttempt) && listing.rejectedAttempt;
    const rejectedBatch=notStarted && current.batchStatus?.attempt===notStarted;
    const rejectedCommand=notStarted && current.commandStatus?.state==="unknown" && current.commandStatus.attempt===notStarted;
    const batchStatus=rejectedBatch?listing.batchStatus:current.batchStatus || listing.batchStatus;
    const script=batchStatus?.script || (scripts.includes(current.script)?current.script:scripts[0]);
    const output=paths.find(p=>p.startsWith("files/") && !current.files?.includes(p.slice(6)) && !interpreter(p));
    const paused=large.find(p=>current.downloads?.includes(p));
    const changed=script!==current.script;
    const commandStatus=commandState(rejectedCommand?null:current.commandStatus,listing.commandStatus);
    const sizes=new Map(listing.artifacts.map(row=>[row.path,row.bytes]));
    update({...current,scripts,script,paths,sizes,large,path:paused||output||paths[0],batchStatus,
      ...(changed && {declaration:"",check:"auto",output:null}),
      ...(commandStatus?.conflict && {output:null}),
      archived:current.archived || listing.archived===true,
      commandStatus,historical:current.historical || !current.scripts,
      checkpoint:batchStatus||rejectedBatch?waitingCheckpoint(batchStatus):changed?null:current.checkpoint});
    if (rejectedCommand || rejectedBatch) return rejected;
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
      const ended=items.find(row=>row.invalidated && (row.snapshot===copy?.snapshot || row.snapshot===transfer?.snapshot));
      if (ended) {
        retire(ended.snapshot);
        return "主机身份已变化，旧同步已终止。未清理远端数据，请新建同步。";
      }
      return items.length?"选择一次同步，读取服务器上保留的文件。":"本工程在这台主机上还没有同步记录。";
    });
  }
  function manage(clear=false) {
    return start(clear?"正在清理缓存…":"正在检查副本和缓存…",async()=>{
      if (clear) {
        const result=await call("clear-cache",{confirmation:copy.storage.confirmation});
        update({...copy,storage:null});
        if (result.removedBytes!==copy.storage.cacheBytes) throw Error("清理回执不符，请重新查看空间。");
        return "已清理 "+amount(result.removedBytes)+" 传输缓存。";
      }
      const storage=await call("storage-info");
      if (!byteCount(storage.snapshotBytes)||!byteCount(storage.cacheBytes)||!/^[a-f0-9]{64}$/.test(storage.confirmation))
        throw Error("未收到有效的空间统计。");
      update({...copy,storage});
    });
  }
  function awaitCheckpoint(pending=copy.batchStatus) {
    update({...copy,batchStatus:pending,checkpoint:waitingCheckpoint(pending),output:null});
  }
  function inspect(mode) {
    if (!guard.live || guard.busy || guard.copy!==copy || copy.archived || copy.commandStatus?.state==="unknown") return;
    if (mode==="plain") {
      if (!copy.batchStatus && !copy.checkpoint?.running) update({...copy,checkpoint:null});
      return;
    }
    return start("正在读取断点…",async()=>{
      awaitCheckpoint();
      const checkpoint=await call("batch-progress",{batchScript:copy.script});
      if (copy.batchStatus && (!validId(copy.batchStatus.attempt) || checkpoint.attempt!==copy.batchStatus.attempt))
        throw Error("批次回执与本次尝试不符，状态未知，请人工核对。");
      if (archivedBatch(checkpoint)) {
        update({...copy,archived:true,checkpoint:null});
        return;
      }
      checkProgress(checkpoint);
      const previous=copy.batchStatus || copy.checkpoint;
      const expected=previous?.attempt===checkpoint.attempt?previous?.expected:undefined;
      update({...copy,batchStatus:settledBatch(checkpoint)?null:copy.batchStatus,
        checkpoint:{...checkpoint,script:copy.script,expected}});
    });
  }
  function run() {
    return start(awaitingReceipt,async()=>{
      const {command,timeoutSec}=scriptPlan(copy);
      if (guard.copy!==copy || copy.archived || copy.batchStatus || copy.commandStatus?.state==="unknown" || !canStart(copy.checkpoint))
        throw Error("请先核对已有计算。");
      const {outputs,error}=outputPlan(copy,hostname);
      if (error) throw Error(error);
      const extra=copy.checkpoint ? {batchScript:copy.script,batchAttempt:makeIntent(),priorAttempt:copy.checkpoint.attempt}:
        {commandAttempt:makeIntent(),priorCommand:copy.commandStatus?.attempt||null};
      const attempt={state:"unknown",attempt:extra.commandAttempt||extra.batchAttempt,script:copy.script,expected:outputs};
      if (copy.checkpoint) awaitCheckpoint(attempt);
      else update({...copy,output:null,commandStatus:attempt});
      let reply;
      try {
        reply=await call("run-command",{command,timeoutSec,...extra,...(outputs.length && {expectedOutputs:outputs})});
      } catch(error) {
        if (guard.live && error.message===rejected) update({...copy,output:null,checkpoint:copy.checkpoint && waitingCheckpoint()});
        throw error;
      }
      if (JSON.stringify(reply.command)!==JSON.stringify(command) || !Number.isInteger(reply.exitCode))
        throw Error("无法确认计算结果，请先刷新文件，避免重复提交。");
      const report={...copy,sizes:null,storage:null,changedOutput:false,output:[reply.stdout,reply.stderr].filter(Boolean).join("\n").slice(-4000)};
      if (copy.checkpoint) {
        const saved=reply.checkpoint || await call("batch-progress",{batchScript:copy.script});
        checkProgress(saved);
        if (saved.attempt!==extra.batchAttempt || saved.mode!=="workstation" ||
            saved.exitCode!==reply.exitCode || (reply.exitCode===0 && !saved.finished))
          throw Error("计算回执与本次批次不符，请刷新断点。");
        report.checkpoint={...saved,script:copy.script,expected:outputs,verification:saved.verification||reply.verification};
      } else {
        if (reply.commandAttempt!==extra.commandAttempt || reply.timeoutSec!==timeoutSec)
          throw Error("普通脚本的操作编号或时限与回执不符，请刷新文件。");
        report.commandStatus={...attempt,state:"finished",exitCode:reply.exitCode,verification:reply.verification};
      }
      update(report);
      const message=reply.exitCode===0?"":"脚本异常结束，退出码 "+reply.exitCode+"。";
      try {return message+await refresh(report);}
      catch {throw Error(message+"未能读取文件，请刷新文件，无需再次提交。");}
    });
  }
  function retrieve() {
    const task={snapshot:copy.snapshot,remoteId:copy.remoteId,path:copy.path,
      attempt:(copy.checkpoint || copy.commandStatus)?.attempt,expectedSha256:recordedSha(copy,hostname)};
    if (copy.large.includes(copy.path)) return transmit(task);
    return start("正在取回并校验结果…",async()=>{
      const [name,blob]=await fetchOutput("download-artifact",task);
      if (!guard.live) return;
      if (!queue.enqueueExport(name,blob)) throw Error("无法加入下载队列。");
      return "已校验 "+name+"，请在下载记录中查看保存状态。";
    });
  }
  function open(record) {
    if (record.invalidated) return start("正在检查同步记录…",async()=>{
      retire(record.snapshot);
      return "主机身份已变化，旧同步已终止。未清理远端数据，请新建同步。";
    });
    if (record.pending) return transmit(record);
    return start("正在读取远程文件…",()=>refresh(record.snapshot===copy?.snapshot?copy:record));
  }
  return {busy,status,error,copy,history,previous,run,retrieve,open,transfer,inspect,manage,
    reopen:()=>start("正在读取远程文件…",()=>refresh({snapshot:copy.snapshot,remoteId:copy.remoteId,archived:copy.archived})),
    sync:()=>transmit({snapshot:makeIntent()}),pause:()=>{guard.pause=true;},resume:()=>transmit(transfer),
    select:fields=>update({...copy,...fields,...(fields.script?{checkpoint:null,output:null,declaration:"",check:"auto"}:{})}),
  };
}

function CopyActions({project,host,hostname,...props}) {
  const {busy,status,error,copy,history,sync,previous,run,retrieve,select,open,reopen,transfer,pause,resume,inspect,manage}=useCopy({project,host,hostname,...props});
  const checkpoint=copy?.checkpoint;
  const locked=!!copy?.batchStatus || !!checkpoint?.running || copy?.commandStatus?.state==="unknown";
  const canRun=copy?.script && !copy.archived && !locked && canStart(checkpoint);
  const plan=canRun && outputPlan(copy,hostname);
  const button=(label,onClick,variant="outline")=>h(Button,{type:"button",size:"sm",variant,disabled:!!busy,onClick},label);
  const row="flex flex-wrap items-center gap-2";
  return h("div",{className:"space-y-2","aria-busy":!!busy},
    h("p",{className:"text-muted-foreground"},
      "同步到 "+host.alias+" 的独立副本，包含工程文件、说明和记忆。只发送缺失的数据块，请先确认可上传。"),
    transfer && h("div",{className:row},
      transfer.totalBytes>0 && h("progress",{"aria-label":"文件传输进度",value:transfer.doneBytes,max:transfer.totalBytes}),
      transfer.totalBytes>0 && h("span",null,amount(transfer.doneBytes)+" / "+amount(transfer.totalBytes)),
      busy ? h(Button,{type:"button",size:"sm",variant:"outline",onClick:pause},"暂停传输"):button("继续传输",resume)),
    h("div",{className:row},button("同步工程",sync),button("历史同步",previous,"ghost"),
      history.length>0 && chooser("选择历史副本",copy?.snapshot||"",[["","选择一次同步"],...history.map((r,i)=>
        [r.snapshot,"第 "+(history.length-i)+" 次 · "+r.remoteId.slice(0,8)+(r.invalidated?" · 已终止":r.pending?" · 继续同步":r.downloads?.length?" · 继续取回":"")])],id=>{
          if (id) open(history.find(r=>r.snapshot===id));
        },!!busy)),
    copy && h("div",{className:row},
      h("code",{className:"w-full break-all text-[11px]","aria-label":"远程执行目录"},host.alias+" · "+hostname+" · ~/sciauto-r3-"+copy.remoteId+"/files"),
      copy.archived && h("p",{role:"status"},"此副本仅供查阅，请取回已有结果，另建副本后再计算。"),
      !copy.archived && copy.scripts.length>0 && chooser("远程脚本",copy.script,copy.scripts.map(s=>[s,s]),script=>select({script}),!!busy||locked),
      !copy.archived && copy.script && chooser("脚本运行方式",checkpoint?"batch":"plain",[["plain","普通脚本"],["batch","分批计算与续算"]],inspect,!!busy||locked),
      !copy.archived && copy.script && !locked && h("span",{className:"text-muted-foreground"},planText(copy)),
      canRun && h(OutputDeclaration,{copy,select,busy,plan}),
      canRun && !plan.error &&
        button(checkpoint?.available?"从断点继续":!checkpoint&&copy.commandStatus?"再次提交计算":"提交计算",run,"default"),
      (!checkpoint || copy.commandStatus?.state==="unknown") && copy.commandStatus && h("p",{className:"break-all text-muted-foreground",role:"status"},commandText(copy.commandStatus,busy)),
      copy.commandStatus?.conflict && button("重新读取副本",reopen),
      button("刷新文件",()=>open(copy)),!copy.storage && button("管理空间",()=>manage(),"ghost")),
    !copy?.archived && checkpoint && h("div",{className:row},
      checkpoint.attempt && h("span",{className:"break-all font-mono text-[11px]"},"分批尝试 "+checkpoint.attempt),
      checkpoint.total>0 && h("progress",{"aria-label":"已保存批次",value:checkpoint.completed,max:checkpoint.total}),
      busy!==awaitingReceipt && h("span",{className:"text-muted-foreground"},checkpointText(checkpoint)),
      button("刷新断点",()=>inspect("batch"),"ghost")),
    copy && h(OutputReport,{copy,hostname}),
    copy?.storage && h(Storage,{key:copy.snapshot,info:copy.storage,button,
      clear:()=>manage(true),cancel:()=>select({storage:null})}),
    copy?.output && h("pre",{className:"max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-lg border p-2"},copy.output),
    copy?.paths.length>0 && h("div",{className:row},
      chooser("远程结果文件",copy.path,copy.paths.map(p=>[p,p]),path=>select({path}),!!busy),
      button(copy.large.includes(copy.path)?(copy.downloads?.includes(copy.path)?"继续取回到工程":"分块取回到工程"):"取回结果",retrieve)),
    (error||busy||status) && h("p",{role:error?"alert":"status",className:error?"sciauto-banner-error":"text-muted-foreground"},error||busy||status));
}

export function RemoteWorkflow({hosts,host,alias,choose,auth,project,request,queue}) {
  if (!alias) return null;
  const choices=hosts.map(r=>[r.version,r.alias]);
  if (!host) choices.unshift(["","选择已认证主机"]);
  return h("section",{className:"sciauto-rail-card space-y-2.5","aria-label":"远程计算"},
    h("div",{className:"flex flex-wrap items-center gap-2"},
      h("strong",{className:"text-foreground"},"远程计算 · "+(project.title||"当前工程")),
      choices.length>1 && chooser("远程计算主机",host?.version||"",choices,choose,false)),
    host ? h(CopyActions,{key:project.id+":"+host.version,host,project:project.id,request,queue,
      password:auth[host.version].password,hostname:auth[host.version].summary}) :
      h("p",{role:"status",className:"text-muted-foreground"},alias+" 的认证已失效，请重新认证或选择其他主机。"));
}
