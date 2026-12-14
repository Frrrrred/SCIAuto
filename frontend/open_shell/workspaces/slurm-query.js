// Shared read-only queries for the settings and host workspaces.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";

const h = react().createElement;
const text = value => typeof value === "string" && value.trim();
export const validJobId = value => (typeof value==="string" || Number.isSafeInteger(value)) && /^[1-9][0-9]*$/.test(value);

export function slurmQuery({alias,version,chat,slurmOp,node="",partition="",job=""}) {
  if (![alias,version,chat].every(text)) throw Error("请选择已保存的主机和工程对话");
  const scope = {alias,version,chat,slurmOp};
  if (slurmOp === "queue") return scope;
  if (slurmOp === "status") {
    const id = typeof job==="string" ? job.trim() : job;
    if (id!=="" && !validJobId(id)) throw Error("请输入有效作业号或留空查询当前作业");
    return {...scope,job:String(id)};
  }
  if (slurmOp !== "preflight") throw Error("未知 Slurm 查询");
  if (!text(node) || !text(partition)) throw Error("预检需要计算节点和分区名");
  return {...scope,node:node.trim(),partition:partition.trim()};
}

function checkPreflight(args,result) {
  const proof = result.idleCheck;
  if (proof?.node !== args.node || proof.partition !== args.partition || result.state.toUpperCase() !== proof.state)
    throw Error("预检回执与所选节点或分区不符");
  if (result.schedulerVerified && (proof.state !== "IDLE" || proof.queueEmpty !== true || !text(result.directory)))
    throw Error("预检回执缺少空闲节点证据");
}

function checkStatus(args,result) {
  if (["not-submitted","submission-unknown"].includes(result.state)) {
    if (result.schedulerVerified || result.jobId) throw Error("作业号与提交状态不符");
    return;
  }
  if (!validJobId(result.jobId) || (args.job && String(result.jobId) !== args.job))
    throw Error("状态回执与作业号不符");
}

function validRecord(row) {
  return validJobId(row?.jobId) && text(row.state) && Number.isSafeInteger(row.observedAt) && row.observedAt > 0;
}

function checkHistory(result) {
  if (result?.source!=="session-history" || result.schedulerVerified!==false ||
      !Array.isArray(result.jobs) || !result.jobs.every(validRecord))
    throw Error("本会话作业记录不完整或来源不符");
  return result;
}

export function checkSlurmQuery(args,result) {
  if (args.slurmOp === "queue") return checkHistory(result);
  if (!text(result?.state) || typeof result.schedulerVerified !== "boolean" || result.source==="session-history")
    throw Error("Slurm 查询回执不完整");
  if (args.slurmOp === "preflight") checkPreflight(args,result);
  else if (args.slurmOp === "status") checkStatus(args,result);
  else throw Error("未知 Slurm 查询");
  return result;
}

function details(result) {
  const proof = result.idleCheck;
  return [result.jobId && "作业号 "+result.jobId, proof?.node, proof?.partition, result.nodes,
    result.statusSource, result.checkedAt, result.directory].filter(text);
}

function History({jobs,onInspect}) {
  return h("div",{"data-slurm-table":"true",className:"space-y-2 rounded-xl border p-2.5 text-xs"},
    h("p",{className:"text-muted-foreground"},"本会话作业记录 · 未实时核验"),
    !jobs.length ? h("p",null,"暂无作业记录") :
      h("table",{className:"sciauto-booktabs-table"},
        h("thead",null,h("tr",null,h("th",null,"作业号"),h("th",null,"上次状态"),h("th",null,"记录时间"),onInspect && h("th",null,"核对"))),
        h("tbody",null,jobs.map(job=>h("tr",{key:job.jobId},
          h("td",null,job.jobId),h("td",null,job.state),h("td",null,new Date(job.observedAt).toLocaleString()),
          onInspect && h("td",null,h(Button,{type:"button",size:"sm",variant:"outline","aria-label":"核对作业 "+job.jobId,
            onClick:()=>onInspect(String(job.jobId))},"核对")))))));
}

export function SlurmQueryResult({result,onInspect}) {
  if (!result) return null;
  if (result.source==="session-history") return h(History,{jobs:result.jobs,onInspect});
  const verified = result.schedulerVerified ? "查询时已核验" : "调度器未核验";
  const state = result.state === "not-submitted" ? "暂无已登记作业" : result.state;
  return h("div",{"data-slurm-table":"true",role:"status",className:"flex flex-wrap gap-1.5 rounded-xl border p-2.5 text-xs"},
    [verified,state,...details(result)].map((label,i)=>h("span",{key:i,className:"sciauto-chip font-mono break-all"},label)));
}
