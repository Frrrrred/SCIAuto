import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
const [{HostsAndComputeWorkspace: Hosts},{CapabilitiesAndSettingsWorkspace: Settings}] =
  await loadShell("workspaces/hosts-workspace.js","workspaces/settings-workspace.js");
const host={alias:"lab",version:"v1",user:"test",hostName:"fixture.invalid",port:22};
const settle=async()=>{await tick();await tick();};
const verifiedHost=()=>({...host,host:"compute"});
test("SSH management provides profiles and terminal without scheduler controls or requests",async t=>{
  const v=await screen(t,{},Hosts,{initialSection:"ssh"});
  assert.ok(v.btn("打开终端"));
  assert.doesNotMatch(v.box.textContent,/作业与队列|查询集群|Slurm/i);
  assert.ok(v.calls.every(([op,p])=>op!=="lab-resources" || p.op==="r12-quota-ledger"));
});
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
    if(op==="run-command")return new Promise(done=>{resolve=()=>done({remoteId,...target,exitCode:0,stdout:"ok"});});
    if(op==="list-artifacts")return {remoteId,commandStatus:{state:"finished",attempt:actions()[1].target.commandAttempt,exitCode:0},
      artifacts:[{path:"files/x.csv"},{path:"files/mean.csv"},{path:"files/a.py"}]};
    if(op==="download-artifact")return {remoteId,path:target.artifact,name:"mean.csv",bytes:1,data:"NA==",sha256:"f".repeat(64)};
  };
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":handler},Hosts,{initialSection:"ssh",downloads:queue});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  const actions=()=>v.calls.filter(([k])=>k==="ssh-project").map(([,p])=>p);
  assert.equal(actions().length,0);
  await v.click("同步工程");
  assert.match(v.box.textContent,/python3 .*a\.py.*120 秒/);
  const run=v.btn("提交计算");
  run.fire("click");run.fire("click");await settle();
  assert.equal(actions().length,2);
  assert.deepEqual(actions()[1].target.command,["python3","./a.py"]);
  assert.match(actions()[1].target.commandAttempt,/^[a-f0-9]{32}$/);
  assert.equal(actions()[1].target.timeoutSec,120);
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

for (const failure of ["disconnect","mismatch"]) test("plain command stays locked until its exact receipt returns "+failure,async t=>{
  const remoteId="b".repeat(32), commands=[];
  let commandStatus;
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({op,target})=>{
    if(op==="migrate")return {remoteId,source:"p",files:{"fit.R":"r"}};
    if(op==="list-artifacts")return {remoteId,artifacts:[{path:"files/fit.R"}],commandStatus};
    if(op==="run-command"){
      commands.push(target);
      if(failure==="disconnect")throw Error("lost reply");
      return {remoteId,...target,commandAttempt:"3".repeat(32),exitCode:0};
    }
  }},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");await v.click("同步工程");
  const stale=v.btn("提交计算")._sciautoProps.onClick;
  await v.click("提交计算");
  const attempt=commands[0].commandAttempt;
  assert.match(attempt,/^[a-f0-9]{32}$/);
  assert.match(v.box.textContent,/状态未知/);
  assert.ok(!v.btn("提交计算"));
  assert.ok(!v.field("脚本运行方式")||v.field("脚本运行方式").disabled);
  commandStatus={state:"finished",attempt:"9".repeat(32),exitCode:0};
  await v.click("刷新文件");
  assert.ok(!v.btn("再次提交计算"));
  stale({});await settle();
  assert.equal(commands.length,1);
  commandStatus={state:"finished",attempt,exitCode:7};
  await v.click("刷新文件");
  assert.match(v.box.textContent,/退出码 7/);
  assert.equal(commands.length,1);
  await v.click("再次提交计算");
  assert.equal(commands[1].priorCommand,attempt);
  assert.notEqual(commands[1].commandAttempt,attempt);
});

test("an unknown script after a restart keeps files accessible but cannot start a job",async t=>{
  const record={snapshot:"1".repeat(32),remoteId:"2".repeat(32)};
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({op})=>{
    if(op==="copy-history")return {items:[record]};
    return {...record,artifacts:[{path:"files/analysis.py"}],commandStatus:{state:"unknown",attempt:"4".repeat(32)}};
  }},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  await v.click("历史同步");await v.fill("选择历史副本",record.snapshot);
  assert.match(v.box.textContent,/状态未知/);
  assert.ok(v.btn("取回结果"));
  assert.ok(!v.btn("提交计算"));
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

test("paused uploads resume the original snapshot without running scripts",async t=>{
  let resolve;
  const remoteId="c".repeat(32),files={"data set/mean.R":"f".repeat(64)};
  const calls=[];
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({target,op})=>{
    calls.push(target);
    assert.equal(op,"migrate");
    assert.ok(target.chunked);
    if(calls.length===1)return new Promise(done=>{resolve=()=>done({remoteId,pending:true,totalBytes:10,doneBytes:4});});
    return {source:"p",remoteId,files};
  }},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  await v.click("同步工程");await v.click("暂停传输");resolve();await settle();
  assert.equal(calls.length,1);
  await v.click("继续传输");
  assert.equal(calls[1].snapshot,calls[0].snapshot);
  assert.equal(calls.length,2);
  assert.ok(v.btn("提交计算"));
  assert.ok(v.calls.every(([op,p])=>op!=="ssh-project" || p.op==="migrate"));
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
  }},Hosts,{initialSection:"ssh"});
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

for (const mode of ["archive","retired",null]) test("a prior non-workstation checkpoint can only be inspected "+mode,async t=>{
  const v=await batchView(t,{...partial,mode});
  assert.match(v.box.textContent,/仅供查阅|人工核对/);
  assert.ok(!v.btn("从断点继续")&&!v.btn("提交计算"));
  assert.ok(!v.field("脚本运行方式")||v.field("脚本运行方式").disabled);
  await v.click("刷新文件");
  assert.ok(v.btn("取回结果"));
  assert.ok(!v.btn("从断点继续")&&!v.btn("提交计算"));
  assert.deepEqual(v.ops.map(r=>r.op),["migrate","batch-progress","list-artifacts"]);
});

test("archived checkpoints cannot be switched to plain mode by an earlier handler",async t=>{
  const status={...partial,mode:"workstation"};
  const v=await batchView(t,status);
  // Capture the actions already queued before the DOM retires its live listeners.
  const stale=v.btn("从断点继续")._sciautoProps.onClick;
  const choose=v.field("脚本运行方式")._sciautoProps.onChange;
  Object.assign(status,{mode:"archive",available:false,reason:"旧调度作业仅供查阅。"});
  await v.click("刷新断点");
  choose({target:{value:"plain"}});await settle();
  stale({});await settle();
  assert.ok(!v.btn("提交计算"));
  assert.ok(!v.ops.some(r=>r.op==="run-command"));
});

for (const source of ["migrate","list-artifacts"]) test("an archived "+source+" receipt keeps files available without launching a command",async t=>{
  const snapshot="d".repeat(32),remoteId="a".repeat(32),ops=[];
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":({op})=>{
    ops.push(op);
    const archived=op===source;
    if(op==="copy-history") return {items:[{snapshot,remoteId}]};
    if(op==="migrate") return {source:"p",remoteId,files:{"task.py":"d"},archived};
    if(op==="list-artifacts") return {remoteId,archived,artifacts:[{path:"files/task.py"},{path:"files/mean.csv"}]};
    throw Error(op);
  }},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.submit();await v.click("关闭");
  if(source==="migrate") await v.click("同步工程");
  else {await v.click("历史同步");await v.fill("选择历史副本",snapshot);}
  assert.ok(!v.btn("提交计算")&&!v.field("脚本运行方式"));
  await v.click("刷新文件");
  assert.ok(!v.btn("提交计算")&&!v.btn("从断点继续"));
  assert.match(v.box.textContent,/仅供查阅/);
  assert.ok(v.btn("取回结果"));
  assert.ok(!ops.includes("run-command"));
});

test("new batches with no prior attempt can still start on a workstation",async t=>{
  const v=await batchView(t,{completed:0,total:null,attempt:null,mode:null,available:false});
  assert.ok(v.btn("提交计算"));
});

async function screen(t,handlers={},View=Hosts,init={}) {
  const {root,box,find}=mount(t), calls=[];
  const api={
    "ssh-hosts":()=>({items:[host]}),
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
  const submit=async()=>{box.all().find(n=>n.tagName==="FORM").fire("submit");await settle();};
  return {box,field,btn,click,fill,render,calls,api,submit};
}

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
  const v=await screen(t,{"ssh-identity":verifiedHost,"ssh-project":()=>({items:[]})},Hosts,{initialSection:"ssh"});
  await v.click("认证测试");await v.fill("SSH 密码或私钥口令","fixture-only");await v.submit();
  assert.match(v.box.textContent,/认证与连通正常/);
  await v.click("关闭");
  await v.click("历史同步");
  const ops=()=>v.calls.filter(([k])=>k==="ssh-project").map(([,p])=>p);
  assert.deepEqual(ops().map(r=>[r.op,r.password]),[["copy-history",""]]);
  await v.render({initialSection:"ssh",session:{id:"next"}});
  assert.ok(!v.btn("历史同步")&&!v.btn("同步工程"));
  assert.equal(ops().length,1);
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
