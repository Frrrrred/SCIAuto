import {n as react} from "./sciauto-jsx-runtime.js";
import {t as Button} from "./sciauto-button-primitive.js";
import {CommandCard,locateCommand} from "./sciauto-command-card.js";
const React=react(), h=React.createElement;
const DagTopologyGraph=typeof React.lazy==="function"?React.lazy(()=>import("./sciauto-dag-workflow.js").then(m=>({default:m.DagTopologyGraph}))):()=>null;
const labels={ready:"已就绪",running:"执行中",complete:"已满足完成条件",resume:"可从检查点恢复",
  stopped:"用户已停止",failed:"执行失败",blocked:"条件无法满足",unknown:"请求结果待查",budget:"请求额度耗尽"};

function researchSummary(result){
  if(result.output)return JSON.stringify(result.output.groups||result.output.fields);
  if(result.papers)return result.query+" · "+result.papers.length+" 篇候选";
  return result.doi+" · "+(result.heading||"未找到章节")+" · "+result.paragraphs.length+" 段";
}

function toolSummary(result){
  if(result.error)return result.error;
  if(result.output||result.papers||result.paragraphs)return researchSummary(result);
  if(result.issues?.length)return result.issues.join("，");
  if(result.mve)return "MVE · "+result.mve.resultStatus+" · "+result.verdict+" · "+result.reportPath;
  if(result.specialistIds)return (result.results||[]).map(r=>r.specialistId+" · "+(r.summary||r.error)+" · "+Object.entries(r.inputVersions||{}).map(([p,v])=>p+"@"+v.slice(0,12)).join(", ")).join("\n");
  if(result.path)return result.path;
  return result.passed?"完成条件逐项通过":JSON.stringify(result);
}

function planLine([id, task]){
  const dependencies=task.after.length?" ← "+task.after.join(", "):"";
  return id+" "+task.title+dependencies;
}

function eventLine(row, tasks){
  const data=row.detail;
  switch(row.kind){
    case "工具":
      return [tasks[data.id]?.title||data.id,data.tool,toolSummary(data.result)].join(" · ");
    case "计划": return Object.entries(data.tasks).map(planLine).join("；");
    case "请求": return "第 "+data.number+" 次模型请求";
    case "模型返回": return data.stop;
    default: return eventDetail(data);
  }
}

function eventDetail(data){
  return data.reason||data.error||data.status||JSON.stringify(data);
}

function timedTool(row,tasks){
  const {timing,parents}=row.detail;
  const after=parents.map(p=>p.id).join("、");
  return h("div",null,eventLine(row,tasks),
    h("div",{className:"text-xs text-muted-foreground","data-task-interval":row.detail.id},
      "执行时间 ",h("time",{dateTime:timing.start},timing.start)," → ",h("time",{dateTime:timing.end},timing.end),
      " · PID ",timing.pid,after&&" · 已完成前驱 "+after));
}

function eventContent(row,tasks,receipts){
  const detail=row.detail;
  if(detail.timing)return timedTool(row,tasks);
  if(detail.tool!=="terminal")return eventLine(row,tasks);
  const title=tasks[detail.id]?.title||detail.id;
  if(row.kind==="工具")return h(CommandCard,{detail,title});
  if(row.kind==="工具派发" && receipts.has(detail.call))
    return h(Button,{type:"button",variant:"link","data-locate-command":detail.call,
      onClick:()=>locateCommand(detail.call)},"定位命令 · "+title);
  return eventLine(row,tasks);
}

export function GoalCard({goal,session,canWrite,request}){
  const [error,setError]=React.useState("");
  const [report,setReport]=React.useState(null);
  const [updated,setUpdated]=React.useState(null);
  const [inspectedNode,setInspectedNode]=React.useState(null);
  const receipts=new Set(goal.events.filter(row=>row.kind==="工具").map(row=>row.detail.call));
  const hasTasks=goal.tasks && Object.keys(goal.tasks).length>0;
  async function openReport(){
    try{setReport(await request("goal-report",{project:session.project,chat:session.id,goal:goal.id}));}
    catch(err){setError(err.message);}
  }
  async function resume(){
    try{await request("resume-goal",{project:session.project,chat:session.id,goal:goal.id});location.reload();}
    catch(err){setError(err.message);}
  }
  async function handleNodeAction(nodeId,nodeOp){
    try{
      setError("");
      const res=await request("lab-resources",{project:session.project,op:"r16-dag",args:{action:"node-action",chat:session.id,goal:goal.id,node:nodeId,nodeOp}});
      if(res?.topology)setUpdated({goal,topology:res.topology});
      if(nodeOp==="inspect"&&res?.node)setInspectedNode(res.node);
    }catch(err){setError(err.message);}
  }
  return h("article",{"aria-label":"目标执行记录","data-goal":goal.id,className:"rounded-xl border p-4 text-sm"},
    h("header",{className:"font-medium"},goal.objective),
    h("p",{role:"status"},labels[goal.status]||goal.status," · ",
      Number.isInteger(goal.reviewRequests) && (goal.team || goal.reviewRequests>0)
        ? "主任务已占用 "+goal.requests+" 次请求 · 子任务已占用 "+goal.reviewRequests+" 次请求"
        : goal.requests+" 次模型请求"),
    goal.team?.automatic&&h("p",{className:"text-xs text-muted-foreground"},"自动分派",
      goal.team.sameModel&&" · 同一模型，使用不同上下文",goal.team.reason&&" · "+goal.team.reason),
    hasTasks&&(React.Suspense?h(React.Suspense,{fallback:null},h(DagTopologyGraph,{goal,topology:updated?.goal===goal?updated.topology:goal.topology,writable:canWrite,onNodeAction:handleNodeAction})):h(DagTopologyGraph,{goal,topology:updated?.goal===goal?updated.topology:goal.topology,writable:canWrite,onNodeAction:handleNodeAction})),
    inspectedNode&&h("pre",{"aria-label":"节点检视摘要",className:"my-2 max-h-36 overflow-auto rounded-lg border bg-muted/30 p-2 font-mono text-xs whitespace-pre-wrap"},JSON.stringify(inspectedNode,null,2)),
    h("ol",{className:"my-3 space-y-2"},goal.events.map(row=>h("li",{key:row.sequence,"data-event":row.kind},
      h("strong",null,row.sequence+". "+row.kind+"　"),eventContent(row,goal.tasks,receipts)))),
    Object.values(goal.outputs).map(file=>h("p",{key:file.path||file.bundlePath,className:"break-all"},
      "工程文件　"+(file.path||file.bundlePath),
      file.runEvidenceDigest&&h("small",{className:"block"},"运行证据 SHA-256　"+file.runEvidenceDigest))),
    goal.outputs.report&&h(Button,{type:"button",onClick:openReport},"打开工程报告"),
    report&&h("section",{"aria-label":"工程报告"},h("pre",{className:"whitespace-pre-wrap"},report.text),
      h("a",{href:report.url,target:"_blank",rel:"noopener noreferrer"},"打开引用原段落")),
    canWrite&&goal.retryExport&&h(Button,{type:"button",onClick:resume},"重新核验并导出"),
    canWrite&&goal.status==="resume"&&h(Button,{type:"button",onClick:resume},"从检查点继续"),
    error&&h("p",{role:"alert"},error));
}
