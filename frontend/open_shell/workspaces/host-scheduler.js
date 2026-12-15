// A session history is a local index. Only a current, owned job may offer cancellation.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { PlaySvg } from "./sciauto-icons.js";
import { StudioSelect } from "../../ui/studio-primitives.js";
import { makeIntent } from "../api/rpc-client.js";
import { slurmQuery, checkSlurmQuery, SlurmQueryResult, validJobId } from "./slurm-query.js";

const R=react(), h=R.createElement;
const modes=[["queue","本会话作业记录"],["status","现场作业状态"],["preflight","节点与分区预检"],["submit","提交作业 (sbatch)"]];
const cancellable=new Set(["PENDING","RUNNING","CONFIGURING","SUSPENDED"]);
const canCancel=row=>row?.sessionOwned===true && row.schedulerVerified===true && cancellable.has(row.state);
const action=(text,onClick,disabled,variant="outline",label=text)=>
  h(Button,{type:"button",size:"sm",variant,"aria-label":label,onClick,disabled},text);

function operation(s,op,job) {
  const {alias,version}=s.host;
  const scope={alias,version,chat:s.chat};
  if (op==="cancel") {
    if (!canCancel(s.result) || job!==s.result.jobId) throw Error("请重新核对作业状态");
    return {...scope,slurmOp:op,job:String(job)};
  }
  const args=slurmQuery({...scope,...s.fields,slurmOp:op==="submit"?"preflight":op,job});
  if (op!=="submit") return args;
  if (s.link?.batchScript) {
    if (s.link.recover && !s.fields.resumeJob) throw Error("请核对原作业状态后选择从此作业续算。");
    const extra={batchScript:s.link.batchScript,batchAttempt:s.fields.batchAttempt};
    if (s.fields.resumeJob) extra.resumeJob=s.fields.resumeJob;
    return {...args,slurmOp:op,extra};
  }
  if (!s.fields.script.trim()) throw Error("请填写要提交的作业脚本");
  return {...args,slurmOp:op,extra:{script:s.fields.script}};
}

function cancellation(args,receipt) {
  if (String(receipt.jobId)!==args.job || !["cancel-requested","cancel-unknown"].includes(receipt.state))
    throw Error("取消回执不符，请核对作业状态");
  if (receipt.state==="cancel-unknown") return "取消结果待核对";
  return receipt.replayed?"已收到此前的取消请求回执，请核对作业状态":"已请求取消，稍后请核对作业状态";
}

function verifiedWrite(args,receipt) {
  if (receipt?.sessionOwned!==true || !validJobId(receipt.jobId))
    throw Error("未收到本会话作业回执，请核对作业状态");
  if (args.slurmOp==="cancel") return cancellation(args,receipt);
  return submission(args,receipt);
}

function submission(args,receipt) {
  if (args.extra?.batchScript && (receipt.batchScript!==args.extra.batchScript ||
      receipt.batchAttempt!==args.extra.batchAttempt || (receipt.resumeJob||null)!==(args.extra.resumeJob||null)))
    throw Error("分批计算回执与本次提交不符，请核对作业状态");
  if (receipt.state!=="submitted" || receipt.idleCheck?.node!==args.node || receipt.idleCheck.partition!==args.partition)
    throw Error("提交回执不符，请核对作业状态");
  if (receipt.replayed) return "作业 "+receipt.jobId+" 已登记，本次未重复提交，请核对作业状态";
  return "已登记作业 "+receipt.jobId+"，请查询实际调度状态";
}

async function send(s,args,write) {
  const {guard,update}=s;
  guard.busy=true;
  update({busy:true,error:"",notice:"",pending:null,result:null});
  try {
    const payload={...args};
    if (args.slurmOp!=="queue" && s.password) payload.password=s.password;
    if (s.link) {
      payload.extra={...args.extra,snapshot:s.link.snapshot};
      if (["preflight","submit"].includes(args.slurmOp)) {
        payload.extra.gpus=Number(s.fields.gpus);
        payload.extra.walltime=s.fields.walltime;
        if (s.fields.cpus) payload.extra.cpus=s.fields.cpus;
        if (s.fields.mem) payload.extra.mem=s.fields.mem;
      }
    }
    const reply=await s.request("lab-resources",{project:s.pid,op:"r15-slurm-action",args:payload});
    if (s.link && args.slurmOp!=="queue" && reply?.remoteId!==s.link.remoteId)
      throw Error("集群作业与所选副本不符");
    if (write) {
      const notice=verifiedWrite(args,reply);
      update({notice,fields:{...s.fields,slurmOp:"status",job:String(reply.jobId),resumeJob:null}});
    } else {
      update({result:checkSlurmQuery(args,reply)});
    }
  } catch (error) {
    const fields=args.slurmOp==="submit"?{...s.fields,slurmOp:"status",job:"",resumeJob:null}:s.fields;
    update({fields,error:[error?.message || "集群请求失败",write && "请先核对状态，避免重复操作"].filter(Boolean).join(" · ")});
  } finally {
    guard.busy=false;
    update({busy:false});
  }
}

function start(s,op=s.fields.slurmOp,job=s.fields.job) {
  if (!s.ready()) return;
  try {
    const args=operation(s,op,job);
    if (op==="submit" || op==="cancel") s.update({pending:args,error:"",notice:""});
    else return send(s,args,false);
  } catch (err) {
    s.update({error:err.message,result:null,notice:""});
  }
}

function Confirm({s}) {
  const cancel=s.pending.slurmOp==="cancel";
  const title=cancel?"确认取消作业 "+s.pending.job:"确认提交作业";
  const resume=s.pending.extra?.resumeJob;
  const info=cancel?"作业 "+s.pending.job:s.pending.node+" · "+s.pending.partition+(resume?" · 续算作业 "+resume:"");
  return h("div",{role:"alertdialog","aria-label":"核对集群操作",className:"flex flex-wrap items-center gap-2"},
    h("span",null,s.host.alias+" · "+info),
    !cancel && s.link && h("span",null,[Number(s.fields.gpus)?s.fields.gpus+" 张 GPU":"仅 CPU",
      (s.fields.cpus||1)+" CPU",s.fields.mem||"512M",s.fields.walltime].join(" · ")),
    action("返回修改",()=>s.update({pending:null}),s.busy,"ghost"),
    action(title,()=>s.ready() && send(s,s.pending,true),s.busy,cancel?"destructive":"default"));
}

function useScheduler(props) {
  const [state,set]=R.useState({fields:{slurmOp:props.link && !props.link.recover?"submit":"queue",partition:"",node:"",job:"",
    script:props.link?.script||"",gpus:"0",walltime:"01:00:00",batchAttempt:props.link?.batchScript?makeIntent():null}});
  const guard=R.useRef({live:false,busy:false}).current;
  R.useLayoutEffect(()=>{guard.live=true;return ()=>{guard.live=false;};},[]);
  const s={...state,...props,guard,update:patch=>{if(guard.live)set(old=>({...old,...patch}));}};
  guard.current=s;
  s.ready=()=>guard.live && !guard.busy && guard.current===s && !s.disabled;
  s.field=(name,label)=>({"aria-label":label,value:s.fields[name],disabled:s.disabled || s.busy,
    onChange:e=>s.ready() && s.update({fields:{...s.fields,[name]:e.target.value},notice:"",error:"",result:null,pending:null})});
  return s;
}

function Fields({s}) {
  const mode=s.fields.slurmOp;
  const input=(name,label,placeholder)=>h("input",{...s.field(name,label),placeholder,className:"w-28 font-mono text-xs"});
  return h("div",{className:"flex flex-wrap items-center gap-1.5"},
    h(StudioSelect,{...s.field("slurmOp","Slurm 操作模式"),className:"text-xs"},
      modes.map(([key,label])=>h("option",{key,value:key},label))),
    mode==="status" && input("job","Slurm 作业号","留空查当前"),
    (mode==="preflight" || mode==="submit") && h(R.Fragment,null,
      input("node","Slurm 计算节点","计算节点"),input("partition","Slurm 分区","分区"),
      s.link && h(StudioSelect,{...s.field("gpus","计算资源"),className:"text-xs"},
        h("option",{value:"0"},"仅 CPU"),h("option",{value:"1"},"1 张 GPU"),
        Number(s.fields.gpus)>1 && h("option",{value:s.fields.gpus},s.fields.gpus+" 张 GPU")),
      s.link && input("walltime","最长运行时间","时:分:秒")),
    h(Button,{type:"button",size:"sm",variant:"default",disabled:s.busy || s.disabled || !!s.pending,
      onClick:()=>start(s),className:"rounded-full gap-1"},h(PlaySvg,{className:"size-3"}),mode==="submit"?"提交作业":"查询集群"));
}

function SessionJobs(props) {
  const s=useScheduler(props);
  const batch=s.link?.batchScript;
  const checkpoint=s.link?.checkpoint;
  const canResume=batch && checkpoint?.available===true && checkpoint.mode==="slurm" &&
    s.result?.batchScript===batch && s.result.batchAttempt===checkpoint.attempt &&
    s.result.schedulerVerified===true && s.result.sessionOwned===true &&
    ["FAILED","TIMEOUT","PREEMPTED","OUT_OF_MEMORY","NODE_FAIL"].includes(s.result.state);
  const resume=()=>s.ready() && s.update({result:null,pending:null,error:"",notice:"请核对计算节点和时限，确认后才会提交新作业。",
    fields:{...s.fields,slurmOp:"submit",resumeJob:String(s.result.jobId),batchAttempt:makeIntent(),
      node:s.result.idleCheck?.node||"", partition:s.result.idleCheck?.partition||"",
      gpus:String(s.result.resources?.gpus??0),walltime:s.result.resources?.walltime||"01:00:00",
      cpus:s.result.resources?.cpus,mem:s.result.resources?.mem}});
  return h("div",{className:"space-y-2"},
    h(Fields,{s}),
    batch && h("div",{className:"flex flex-wrap items-center gap-2"},
      h("span",{className:"break-all"},batch+(s.fields.resumeJob?" · 原作业 "+s.fields.resumeJob:" · 分批计算")),
      action("查看断点",s.link.inspect,s.busy,"ghost")),
    s.fields.slurmOp==="submit" && !batch && h("textarea",{...s.field("script","sbatch 作业脚本内容"),rows:4,
      placeholder:"填写作业脚本，确认后才会提交",className:"w-full font-mono text-[11px]"}),
    s.error && h("p",{role:"alert",className:"sciauto-banner-error rounded-lg p-2"},s.error),
    s.notice && h("p",{role:"status",className:"sciauto-banner-ok rounded-lg p-2"},s.notice),
    h(SlurmQueryResult,{result:s.result,onInspect:id=>start(s,"status",id)}),
    s.result?.schedulerVerified && s.result.sessionOwned && typeof s.result.logTail==="string" && s.result.logTail &&
      h("details",{className:"rounded-lg border p-2 text-xs"},
        h("summary",{className:"cursor-pointer"},s.result.logTruncated?"作业日志 · 末尾 16 KiB":"作业日志"),
        h("pre",{className:"mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-all"},s.result.logTail)),
    canResume && action("从此作业续算",resume,s.busy || s.disabled),
    s.link && s.result?.schedulerVerified && s.result.sessionOwned && s.result.state==="COMPLETED" &&
      action("查看作业结果",s.link.results,s.busy),
    s.pending ? h(Confirm,{s}) : canCancel(s.result) && action("取消作业",()=>start(s,"cancel",s.result.jobId),s.disabled,"destructive"));
}

export function HostScheduler({hosts,pid,chat,request,writable,auth,busy,link,unlink}) {
  const [alias,choose]=R.useState("");
  const host=hosts.find(row=>row.alias===(link?.alias||alias)) || hosts[0];
  const panel=R.useRef(null);
  R.useEffect(()=>{if (link) panel.current?.scrollIntoView?.({block:"nearest"});},[link]);
  if (!host) return h("p",null,"请先添加远程 SSH 集群节点。");
  if (!pid || !chat) return h("p",null,"请选择工程和对话后再操作集群。");
  if (!writable) return h("p",null,"当前工程只读，无法操作集群。");
  return h("div",{className:"space-y-2",ref:panel},
    link ? h("div",{className:"flex flex-wrap items-center gap-2"},
      h("strong",null,link.alias+" · 副本 "+link.remoteId.slice(0,8)),action("返回常规作业",unlink,busy,"ghost")) :
    h(StudioSelect,{"aria-label":"Slurm 目标集群",value:host.alias,onChange:e=>choose(e.target.value),className:"text-xs"},
      hosts.map(row=>h("option",{key:row.alias,value:row.alias},row.alias))),
    h(SessionJobs,{key:JSON.stringify([pid,chat,host.alias,host.version,link?.snapshot,link?.script,link?.batchScript]),host,pid,chat,request,link,
      disabled:busy,password:auth[host.version]?.password}));
}
