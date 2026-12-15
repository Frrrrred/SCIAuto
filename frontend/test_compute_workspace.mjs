import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
const [{HostsAndComputeWorkspace: Hosts},{CapabilitiesAndSettingsWorkspace: Settings}] =
  await loadShell("workspaces/hosts-workspace.js","workspaces/settings-workspace.js");
const host={alias:"lab",version:"v1",user:"test",hostName:"fixture.invalid",port:22};
const proof={node:"compute17",partition:"science",state:"IDLE",queueEmpty:true};
const job={state:"RUNNING",jobId:"721",sessionOwned:true,schedulerVerified:true};
const history={source:"session-history",schedulerVerified:false,jobs:[{jobId:"721",state:"RUNNING",observedAt:1800000000000}]};
const results={queue:history,status:job,preflight:{state:"idle",directory:"work",schedulerVerified:true,idleCheck:proof},
  submit:{jobId:"721",state:"submitted",sessionOwned:true,idleCheck:proof},cancel:{jobId:"721",state:"cancel-requested",sessionOwned:true}};
const settle=async()=>{await tick();await tick();};
const verifiedHost=()=>({...host,host:"compute"});
test("typing a password never restores the trigger until the dialog closes",async t=>{
  const listeners=new Map();
  let restores=0;
  globalThis.window={addEventListener:(k,f)=>listeners.set(k,f),removeEventListener:k=>listeners.delete(k)};
  globalThis.document={activeElement:{focus(){restores++;}}};
  t.after(()=>{delete globalThis.window;delete globalThis.document;});
  const v=await screen(t,{},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");
  const label="SSH 密码或私钥口令", input=v.field(label);
  globalThis.document.activeElement=input;
  for(const c of "aZ2 #9?") {
    await v.fill(label,input.value+c);
    assert.equal(v.field(label),input);
    assert.equal(restores,0);
  }
  listeners.get("keydown")({key:"Escape"});
  await settle();
  assert.ok(!v.field(label));
  assert.equal(restores,1);
});

test("verified host opens a login terminal without project upload or local shell",async t=>{
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-terminal":p=>p.op==="workspace"?{sessions:[]}:{}},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");
  await v.fill("SSH 密码或私钥口令","fixture");
  await v.submit();
  await v.click("进入终端");
  const actions=v.calls.filter(([k])=>k==="ssh-terminal").map(([,p])=>p);
  assert.deepEqual(actions.map(p=>p.op),["workspace","create"]);
  assert.ok(actions.every(p=>p.alias==="lab"&&p.version==="v1"&&p.args.direct));
  assert.equal(actions[0].args.password,undefined);
  assert.equal(actions[1].args.password,"fixture");
  assert.ok(!v.calls.some(([k])=>k.startsWith("terminal-")||k==="ssh-project"));
});
test("explicit sync, one submission and a verified export use a single snapshot",async t=>{
  let calls=[],resolve;
  const queue={enqueueExport:(...a)=>{calls.push(a);return true;},getSnapshot:()=>({rows:[]}),subscribe:()=>()=>{}};
  const handler=({op,target})=>{
    const remoteId="b".repeat(32);
    if(op==="migrate")return {source:"p",remoteId,files:{"a.py":"a".repeat(64),"x.csv":"b".repeat(64)}};
    if(op==="run-command")return new Promise(done=>{resolve=()=>done({remoteId,command:target.command,exitCode:0,stdout:"ok"});});
    if(op==="list-artifacts")return {remoteId,artifacts:[{path:"files/x.csv"},{path:"files/mean.csv"},{path:"files/a.py"}]};
    if(op==="download-artifact")return {remoteId,path:target.artifact,name:"mean.csv",bytes:1,data:"NA==",sha256:"f".repeat(64)};
  };
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":handler},Hosts,{initialSection:"ssh",downloads:queue});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  const actions=()=>v.calls.filter(([k])=>k==="ssh-project").map(([,p])=>p);
  assert.equal(actions().length,0);
  await v.click("同步工程");
  const run=v.btn("提交计算");
  run.fire("click");run.fire("click");await settle();
  assert.equal(actions().length,2);
  assert.deepEqual(actions()[1].target.command,["python3","./a.py"]);
  resolve();await settle();
  assert.match(v.box.textContent,/计算完成/);
  await v.click("取回结果");
  assert.deepEqual(actions().map(p=>p.op),["migrate","run-command","list-artifacts","download-artifact"]);
  assert.ok(actions().every(p=>p.target.snapshot===actions()[0].target.snapshot));
  assert.equal(actions().at(-1).target.artifact,"files/mean.csv");
  assert.equal(calls[0][0],"mean.csv");
  v.api["ssh-project"]=()=>({...handler(actions().at(-1)),remoteId:"a".repeat(32)});
  await v.click("取回结果");
  assert.equal(calls.length,1);
  assert.match(v.box.textContent,/副本不符/);
});

test("reopening an older copy reads its actual files without a new upload or job",async t=>{
  const old={snapshot:"a".repeat(32),remoteId:"b".repeat(32)};
  const latest={snapshot:"c".repeat(32),remoteId:"d".repeat(32)};
  const ops=[];
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({op,target,password})=>{
    ops.push(op);
    if(op==="copy-history"){
      assert.equal(password,"");
      return {items:[latest,old]};
    }
    assert.equal(target.snapshot,old.snapshot);
    return {remoteId:old.remoteId,artifacts:[{path:"files/old.R"},{path:"files/results.csv"}]};
  }},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.fill("SSH 密码或私钥口令","test");
  await v.submit();await v.click("关闭");
  await v.click("历史同步");
  await v.fill("选择历史副本",old.snapshot);
  assert.match(v.box.textContent,/old\.R/);
  assert.match(v.box.textContent,/results\.csv/);
  await v.click("刷新文件");
  assert.deepEqual(ops,["copy-history","list-artifacts","list-artifacts"]);
});

test("history highlights the interrupted result and continues it without a second submission",async t=>{
  const snapshot="a".repeat(32),remoteId="b".repeat(32),path="files/large.bin";
  const ops=[];
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({op,target})=>{
    ops.push(op);
    if(op==="copy-history")return {items:[{snapshot,remoteId,downloads:[path]}]};
    if(op==="list-artifacts")return {remoteId,artifacts:[{path:"files/small.csv"},{path,bytes:24000000}]};
    assert.equal(target.snapshot,snapshot);
    assert.equal(target.artifact,path);
    return {path,remoteId,name:"large.bin",sha256:"0".repeat(64)};
  }},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  await v.click("历史同步");await v.fill("选择历史副本",snapshot);
  await v.click("继续取回到工程");
  assert.match(v.box.textContent,/已校验并保存到当前工程/);
  assert.deepEqual(ops,["copy-history","list-artifacts","fetch-result"]);
});

test("paused uploads resume the original snapshot, then submit an explicitly confirmed CPU job",async t=>{
  let resolve;
  const remoteId="c".repeat(32),files={"data set/mean.R":"f".repeat(64)};
  const calls=[];
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({target,op})=>{
    calls.push(target);
    assert.equal(op,"migrate");
    assert.ok(target.chunked);
    if(calls.length===1)return new Promise(done=>{resolve=()=>done({remoteId,pending:true,totalBytes:10,doneBytes:4});});
    return {source:"p",remoteId,files};
  },"lab-resources":p=>({...results[p.args.slurmOp],remoteId})},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  await v.click("同步工程");await v.click("暂停传输");resolve();await settle();
  assert.equal(calls.length,1);
  await v.click("继续传输");
  assert.equal(calls[1].snapshot,calls[0].snapshot);
  await v.click("用 Slurm 运行");
  await v.fill("Slurm 计算节点",proof.node);await v.fill("Slurm 分区",proof.partition);
  await v.click("提交作业");
  assert.equal(v.actions().length,0);
  await v.click("确认提交作业");
  const extra=v.actions().at(-1).extra;
  assert.equal(extra.snapshot,calls[0].snapshot);
  assert.equal(extra.gpus,0);
  assert.match(extra.script,/Rscript '\.\/data set\/mean\.R'/);
  await v.click("查询集群");
  assert.equal(v.actions().at(-1).extra.snapshot,extra.snapshot);
  await v.fill("Slurm 操作模式","queue");
  await v.click("查询集群");
  assert.equal(v.actions().at(-1).extra.snapshot,extra.snapshot);
  assert.equal(v.actions().at(-1).password,undefined);
});

test("remote space inspection requires a second confirmation before cache cleanup",async t=>{
  const ops=[],remoteId="5".repeat(32),confirmation="7".repeat(64);
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({op,target})=>{
    ops.push(op);
    if(op==="migrate")return {remoteId,source:"p",files:{"task.R":"a"}};
    if(op==="storage-info")return {remoteId,snapshotBytes:1200,cacheBytes:1048576,blocks:1,confirmation};
    assert.equal(target.confirmation,confirmation);
    return {remoteId,removedBytes:1048576};
  }},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  await v.click("同步工程");await v.click("管理空间");
  assert.match(v.box.textContent,/1.0 MiB/);
  await v.click("清理传输缓存");await v.click("保留缓存");
  assert.deepEqual(ops,["migrate","storage-info"]);
  await v.click("清理传输缓存");await v.click("确认清理缓存");
  assert.match(v.box.textContent,/已清理/);
  assert.equal(ops.at(-1),"clear-cache");
});

async function batchView(t, checkpoint, handlers={}) {
  const remoteId="c".repeat(32),script="job.R",ops=[];
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({op,target})=>{
    ops.push({op,target});
    if(op==="migrate")return {source:"p",remoteId,files:{[script]:"x"}};
    if(op==="batch-progress")return {remoteId,...checkpoint};
    if(op==="list-artifacts")return {remoteId,artifacts:[{path:"files/job.R"}]};
    if(op==="run-command")return handlers.run(target,remoteId);
    throw Error(op);
  },"lab-resources":({args})=>({...results[args.slurmOp],remoteId,...handlers.slurm?.(args)})},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");await v.click("同步工程");
  await v.fill("脚本运行方式","batch");
  return {...v,ops};
}

const partial={completed:2,total:5,available:true,running:false,finished:false,attempt:"a".repeat(32)};

test("a lost workstation receipt requires a refresh and cannot relaunch a stale attempt",async t=>{
  const checkpoint={...partial,mode:"workstation"};
  const v=await batchView(t,checkpoint,{run(){throw Error("connection reset");}});
  assert.match(v.box.textContent,/2 \/ 5/);
  await v.click("从断点继续");
  const direct=v.ops.find(r=>r.op==="run-command").target;
  assert.equal(direct.batchScript,"job.R");
  assert.match(direct.batchAttempt,/^[0-9a-f]{32}$/);
  assert.equal(direct.priorAttempt,partial.attempt);
  assert.ok(!v.btn("从断点继续")&&!v.btn("提交计算"));
  assert.match(v.box.textContent,/刷新断点/);
  Object.assign(checkpoint,{available:false,finished:true,completed:5,attempt:direct.batchAttempt,exitCode:0});
  await v.click("刷新断点");
  assert.match(v.box.textContent,/分批计算已完成/);
  assert.equal(v.ops.filter(r=>r.op==="run-command").length,1);
});

test("completed counters alone cannot release a failed or unconfirmed result",async t=>{
  const checkpoint={...partial,mode:"workstation",completed:5,available:false,finished:true};
  const v=await batchView(t,checkpoint);
  assert.doesNotMatch(v.box.textContent,/分批计算已完成/);
  assert.match(v.box.textContent,/核对/);
  Object.assign(checkpoint,{finished:false,exitCode:9,reason:"脚本退出码为 9，请核对最终输出。"});
  await v.click("刷新断点");
  assert.match(v.box.textContent,/退出码为 9/);
  assert.ok(!v.btn("从断点继续")&&!v.btn("提交计算"));
});

test("a workstation result with the wrong attempt cannot report success",async t=>{
  const v=await batchView(t,{...partial,mode:"workstation"},{run:(target,remoteId)=>({
    remoteId,command:target.command,exitCode:0,checkpoint:{...partial,finished:true,exitCode:0,available:false,completed:5}
  })});
  await v.click("从断点继续");
  assert.match(v.box.textContent,/回执.*不符/);
  assert.doesNotMatch(v.box.textContent,/计算完成/);
  assert.ok(!v.btn("从断点继续"));
});

test("resuming Slurm binds the verified job to the actual checkpoint and restores resources",async t=>{
  let reply={state:"TIMEOUT",batchScript:"job.R",batchAttempt:"e".repeat(32),logTail:"step 2 saved",idleCheck:proof,
    resources:{gpus:1,walltime:"03:20:00",cpus:2,mem:"4G"}};
  const v=await batchView(t,{...partial,mode:"slurm"},{slurm:args=>args.slurmOp==="status"?reply:args.extra});
  await v.click("用 Slurm 运行");
  await v.fill("Slurm 操作模式","status");await v.fill("Slurm 作业号","721");await v.click("查询集群");
  assert.match(v.box.textContent,/step 2 saved/);
  assert.ok(!v.btn("从此作业续算"));
  reply.batchAttempt=partial.attempt;
  reply.batchScript="unrelated.py";
  await v.click("查询集群");assert.ok(!v.btn("从此作业续算"));
  reply.batchScript="job.R";
  await v.click("查询集群");
  await v.click("从此作业续算");
  assert.equal(v.actions().length,3);
  await v.click("提交作业");
  assert.match(v.box.textContent,/1 张 GPU.*03:20:00/);
  await v.click("确认提交作业");
  const {extra}=v.actions().at(-1);
  assert.equal(extra.batchScript,"job.R");
  assert.equal(extra.resumeJob,"721");
  assert.equal(extra.script,undefined);
  assert.equal(extra.gpus,1);
  assert.equal(extra.cpus,2);
  assert.equal(extra.mem,"4G");
  assert.equal(extra.walltime,"03:20:00");
  assert.match(extra.batchAttempt,/^[0-9a-f]{32}$/);
});

test("lost Slurm submission opens the current registration query without an automatic retry",async t=>{
  const v=await batchView(t,{completed:0,total:null,attempt:null,available:false,running:false,finished:false},
    {slurm:args=>{if(args.slurmOp==="submit") throw Error("lost");return {state:"submission-unknown",jobId:null,schedulerVerified:false};}});
  await v.click("用 Slurm 运行");
  await v.fill("Slurm 计算节点",proof.node);await v.fill("Slurm 分区",proof.partition);
  await v.click("提交作业");await v.click("确认提交作业");
  assert.ok(v.btn("查询集群")&&!v.btn("提交作业"));
  await v.click("查询集群");
  assert.deepEqual(v.actions().map(row=>row.slurmOp),["submit","status"]);
  assert.equal(v.actions()[1].job,"");
  assert.equal(v.actions()[0].extra.snapshot,v.actions()[1].extra.snapshot);
});

async function screen(t,handlers={},View=Hosts,init={}) {
  const {root,box,find}=mount(t), calls=[];
  const api={
    "ssh-hosts":()=>({items:[host]}),
    "lab-resources":p=>p.op==="r15-slurm-action"?results[p.args.slurmOp]:{},
    "members":()=>({items:[]}),"terminal-create":()=>{throw Error("offline");},
    "terminal-list":()=>({sessions:[]}),...handlers};
  async function request(op,b) {
    calls.push([op,b]);
    return api[op]?api[op](b):{items:[]};
  }
  const render=async(extra={})=>{
    root.render(h(View,{project:{id:"p"},session:{id:"c"},writable:true,request,initialSection:"connectors",...extra}));
    await settle();
  };
  await render(init);
  const field=k=>find("aria-label",k);
  const btn=k=>field(k)||box.all().find(n=>n.tagName==="BUTTON"&&n.textContent.trim()===k);
  const click=async k=>{assert.ok(btn(k),k);btn(k).fire("click");await settle();};
  const fill=async(k,v)=>{
    const el=field(k);assert.ok(el,k);el.value=v;el.fire(el.events.input?"input":"change");await settle();
  };
  const actions=()=>calls.filter(([,b])=>b?.op==="r15-slurm-action").map(([,b])=>b.args);
  const submit=async()=>{box.all().find(n=>n.tagName==="FORM").fire("submit");await settle();};
  return {box,field,btn,click,fill,render,calls,actions,api,submit};
}

test("history is local, only a matching live session job permits explicit cancellation", async t=>{
  const v=await screen(t);
  await v.click("查询集群");
  assert.deepEqual(v.actions(),[{alias:"lab",version:"v1",chat:"c",slurmOp:"queue"}]);
  assert.ok(!v.btn("取消作业"));
  await v.click("核对作业 721");
  assert.equal(v.actions().at(-1).job,"721");
  assert.match(v.box.textContent,/RUNNING/);
  await v.click("取消作业");
  assert.equal(v.actions().length,2);
  await v.click("确认取消作业 721");
  assert.equal(v.actions().at(-1).slurmOp,"cancel");
  assert.match(v.box.textContent,/已请求取消/);
  assert.ok(!v.btn("取消作业"));
});

test("status errors, non-owned, historical and completed jobs cannot be cancelled",async t=>{
  const v=await screen(t);
  await v.fill("Slurm 操作模式","status");
  await v.fill("Slurm 作业号","721");
  for (const row of [null,{...job,jobId:"722"},{...job,sessionOwned:false},{...job,schedulerVerified:false},{...job,state:"COMPLETED"}]) {
    v.api["lab-resources"]=()=>row;
    await v.click("查询集群");
    assert.ok(!v.btn("取消作业"));
    if(!row||row.jobId!=="721")assert.ok(v.box.all().some(n=>n.attrs.role==="alert"));
  }
});

test("a list disguised as a job ID is never accepted as a live job or a submission receipt",async t=>{
  const v=await screen(t,{"lab-resources":p=>({...results[p.args.slurmOp],jobId:["721"]})});
  await v.fill("Slurm 操作模式","status");
  await v.fill("Slurm 作业号","721");
  await v.click("查询集群");
  assert.ok(!v.btn("取消作业"));
  assert.match(v.box.textContent,/作业号不符/);
  await v.fill("Slurm 操作模式","submit");
  await v.fill("Slurm 计算节点",proof.node);
  await v.fill("Slurm 分区",proof.partition);
  await v.fill("sbatch 作业脚本内容","echo ok");
  await v.click("提交作业");await v.click("确认提交作业");
  assert.match(v.box.textContent,/未收到本会话作业回执/);
});

test("preflight and explicit script submission bind the same node and partition, no double click",async t=>{
  const v=await screen(t);
  await v.fill("Slurm 操作模式","preflight");
  await v.click("查询集群");
  assert.equal(v.actions().length,0);
  await v.fill("Slurm 计算节点",proof.node);
  await v.fill("Slurm 分区",proof.partition);
  await v.click("查询集群");
  assert.equal(v.actions()[0].node,proof.node);
  await v.fill("Slurm 操作模式","submit");
  await v.click("提交作业");
  assert.equal(v.actions().length,1);
  const text="#!/bin/sh\necho ok\n";
  await v.fill("sbatch 作业脚本内容",text);
  await v.click("提交作业");
  const confirm=v.btn("确认提交作业");
  confirm.fire("click");confirm.fire("click");await settle();
  assert.equal(v.actions().length,2);
  assert.deepEqual(v.actions()[1],{...v.actions()[0],slurmOp:"submit",extra:{script:text}});
  assert.match(v.box.textContent,/721/);
});

test("recovered receipts identify the original job without implying another dispatch",async t=>{
  const v=await screen(t,{"lab-resources":p=>({...results[p.args.slurmOp],replayed:p.args.slurmOp!=="status"})});
  await v.fill("Slurm 操作模式","submit");
  await v.fill("Slurm 计算节点",proof.node);
  await v.fill("Slurm 分区",proof.partition);
  await v.fill("sbatch 作业脚本内容","echo ok");
  await v.click("提交作业");await v.click("确认提交作业");
  assert.match(v.box.textContent,/721.*未重复提交/);
  await v.click("查询集群");
  await v.click("取消作业");await v.click("确认取消作业 721");
  assert.match(v.box.textContent,/此前的取消请求/);
  assert.doesNotMatch(v.box.textContent,/已请求取消/);
});

test("failed submission and uncertain cancellation direct the user to check registration",async t=>{
  const v=await screen(t);
  await v.fill("Slurm 操作模式","submit");
  await v.fill("Slurm 计算节点",proof.node);
  await v.fill("Slurm 分区",proof.partition);
  await v.fill("sbatch 作业脚本内容","echo ok");
  v.api["lab-resources"]=()=>null;
  await v.click("提交作业");await v.click("确认提交作业");
  assert.match(v.box.textContent,/核对/);
  await v.fill("Slurm 操作模式","status");
  v.api["lab-resources"]=()=>job;
  await v.click("查询集群");
  await v.click("取消作业");
  v.api["lab-resources"]=()=>({...job,state:"cancel-unknown"});
  await v.click("确认取消作业 721");
  assert.doesNotMatch(v.box.textContent,/已取消作业/);
  assert.match(v.box.textContent,/取消结果待核对/);
});

test("changing conversations discards old responses and revoked controls cannot send requests",async t=>{
  const pending=Promise.withResolvers();
  const v=await screen(t);
  v.api["lab-resources"]=()=>pending.promise;
  await v.fill("Slurm 操作模式","status");
  const stale=v.btn("查询集群").events.click;
  await v.click("查询集群");
  await v.render({session:{id:"other"},writable:false});
  pending.resolve(job);await settle();
  stale({});await settle();
  assert.equal(v.actions().length,1);
  assert.doesNotMatch(v.box.textContent,/RUNNING/);
  assert.ok(!v.btn("移除 SSH 主机 lab") || v.btn("移除 SSH 主机 lab").attrs.disabled!==undefined);
});

const fingerprint="SHA256:"+"A".repeat(43);
const firstHost={alias:host.alias,version:host.version,confirmation:{
  hostName:host.hostName,port:host.port,algorithm:"ssh-ed25519",fingerprint}};

test("first SSH use displays a fingerprint and waits for a separate explicit confirmation",async t=>{
  const v=await screen(t,{"ssh-identity":()=>firstHost,
    "ssh-confirm-host":args=>args});
  await v.click("认证测试"); await v.fill("SSH 密码或私钥口令","session-only"); await v.submit();
  assert.ok(v.box.textContent.includes(fingerprint));
  assert.ok(!v.box.textContent.includes("session-only"));
  assert.equal(v.calls.filter(([name])=>name==="ssh-confirm-host").length,0);
  assert.ok(!v.field("SSH 密码或私钥口令"));
  v.api["ssh-identity"]=()=>({alias:host.alias,version:host.version,host:"compute"});
  await v.click("确认指纹并连接");
  const trust=v.calls.filter(([name])=>name==="ssh-confirm-host");
  assert.deepEqual(trust,[["ssh-confirm-host",{alias:host.alias,version:host.version,fingerprint}]]);
  assert.equal(v.calls.filter(([name])=>name==="ssh-identity").length,2);
  assert.match(v.box.textContent,/认证与连通正常/);
});

test("closing or receiving a different endpoint cannot approve the presented key",async t=>{
  const v=await screen(t,{"ssh-identity":()=>firstHost});
  await v.click("认证测试");await v.submit();await v.click("取消");
  v.api["ssh-identity"]=()=>({...firstHost,confirmation:{...firstHost.confirmation,port:2222}});
  await v.click("认证测试");await v.submit();
  assert.ok(!v.btn("确认指纹并连接"));
  assert.match(v.box.textContent,/指纹回执不符/);
  assert.ok(!v.calls.some(([name])=>name==="ssh-confirm-host"));
});

test("invalid host proof never authenticates and reopening starts with an empty field",async t=>{
  const v=await screen(t,{"ssh-identity":()=>({...host,version:"other",host:"observed"})});
  await v.click("认证测试");
  await v.fill("SSH 密码或私钥口令","dummy");
  await v.submit();
  assert.doesNotMatch(v.box.textContent,/认证与连通正常/);
  await v.click("关闭");
  await v.click("认证测试");
  assert.equal(v.field("SSH 密码或私钥口令").value,"");
});

test("settings diagnostics obey catalogue permissions and only refresh a verified current probe",async t=>{
  let allowed=false;
  const items=[{name:"local",version:"v1",catalogue:{status:"complete",lastComplete:{tools:["read"]}}}];
  const v=await screen(t,{connectors:()=>({items,canWrite:false,canProbe:allowed}),
    "probe-connector":()=>({registrationVersion:"v1",catalogStatus:"complete",tools:["read"]})},Settings,{initialSection:"runtime"});
  const label="核验目录 local";
  if(v.btn(label)) await v.click(label);
  assert.equal(v.calls.filter(([k])=>k==="probe-connector").length,0);
  allowed=true;
  await v.render({project:{id:"second"},initialSection:"runtime"});
  const count=v.calls.filter(([k])=>k==="connectors").length;
  await v.click(label);
  assert.equal(v.calls.filter(([k])=>k==="connectors").length,count+1);
  assert.equal(v.calls.filter(([k])=>k==="probe-connector").length,1);
});

test("host credentials do not follow another conversation or appear in a history request",async t=>{
  const v=await screen(t,{"ssh-identity":()=>({alias:host.alias,version:host.version,host:"lab.invalid"})});
  await v.click("认证测试");await v.fill("SSH 密码或私钥口令","fixture-only");await v.submit();
  assert.match(v.box.textContent,/认证与连通正常/);
  await v.click("关闭");
  await v.click("查询集群");
  assert.equal(v.actions().at(-1).password,undefined);
  await v.fill("Slurm 操作模式","status");
  await v.click("查询集群");
  assert.equal(v.actions().at(-1).password,"fixture-only");
  await v.render({session:{id:"next"}});
  await v.fill("Slurm 操作模式","status");
  await v.click("查询集群");
  assert.equal(v.actions().at(-1).password,undefined);
});

test("profile changes need verified receipts and a stale removal cannot be confirmed",async t=>{
  const hosts=[host];
  const v=await screen(t,{"drop-ssh":()=>({removed:false}),"ssh-hosts":()=>({items:[...hosts]}),
    "put-ssh":({fields})=>{
      const row={...fields,version:"v2"};
      hosts.push(row);
      return row;
    }});
  await v.click("移除 SSH 主机 lab");
  assert.ok(!v.calls.some(([k])=>k==="drop-ssh"));
  await v.click("确认移除");
  assert.match(v.box.textContent,/移除回执/);
  const confirm=v.btn("确认移除").events.click;
  await v.click("保留");
  confirm({});await settle();
  assert.equal(v.calls.filter(([k])=>k==="drop-ssh").length,1);
  await v.click("添加 SSH 主机");
  await v.fill("SSH 主机别名","worker");
  await v.fill("SSH 用户名","test");
  await v.fill("SSH 主机地址","worker.invalid");
  await v.fill("SSH 端口","0");await v.submit();
  assert.equal(v.calls.filter(([k])=>k==="put-ssh").length,0);
  await v.fill("SSH 端口","22");await v.submit();
  assert.equal(v.calls.filter(([k])=>k==="put-ssh").length,1);
  assert.ok(!v.field("SSH 主机别名"));
  v.api["drop-ssh"]=()=>({removed:true});
  v.api["ssh-hosts"]=()=>({items:[]});
  await v.click("移除 SSH 主机 lab");await v.click("确认移除");
  assert.match(v.box.textContent,/尚未配置/);
});

test("a malformed diagnostic probe reports failure without publishing a successful refresh",async t=>{
  const v=await screen(t,{connectors:()=>({items:[{name:"local",version:"v1"}],canProbe:true,canWrite:true}),
    "probe-connector":()=>({registrationVersion:"other",catalogStatus:"complete",tools:[]})},Settings,{initialSection:"runtime"});
  const count=v.calls.filter(([k])=>k==="connectors").length;
  await v.click("核验目录 local");
  assert.match(v.box.textContent,/连接器回执无效/);
  assert.equal(v.calls.filter(([k])=>k==="connectors").length,count);
});
