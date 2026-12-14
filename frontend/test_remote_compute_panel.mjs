import test from "node:test";
import assert from "node:assert/strict";
import { loadShell, mount, tick, h } from "./tests/shell_dom.mjs";

const [{ ConnectorsAndRemoteComputePanel: Panel }] = await loadShell("workspaces/settings-suite.js");
const host = {alias:"cluster", user:"demo", hostName:"compute.invalid", port:22, note:"lab", version:"1".repeat(32)};
const other = {...host, alias:"backup", version:"2".repeat(32)};
const server = {name:"library",version:"3".repeat(32)};
const catalogue = {registrationVersion:server.version, catalogStatus:"complete", tools:["find_paper","read_paper"]};
const preflight = {state:"idle",schedulerVerified:true,directory:"/research/demo",
  idleCheck:{node:"gpu03",partition:"batch",state:"IDLE",queueEmpty:true}};
const settle = async()=>{await tick();await tick();};

async function setup(t, overrides={}, props={}) {
  const {root,box,find} = mount(t), calls=[];
  const api = {
    "ssh-hosts":()=>({items:[host]}), "lab-resources":({op})=>op==="r15-mcp-tools"?catalogue:preflight,
    "ssh-identity":()=>({alias:host.alias,version:host.version,host:"ok.invalid"}),
    "drop-ssh":()=>({removed:true}), "drop-connector":()=>({removed:true}),
    "put-connector":({entry})=>({...entry,version:server.version}),"put-ssh":({fields})=>({...fields,version:host.version}),
    ecosystem:()=>({}), connectors:()=>({items:[server]}), "lab-catalog":()=>({items:[]}), ...overrides
  };
  const request = async (op,args) => {
    calls.push([op,args]);
    return api[op](args);
  };
  const render = async patch => {
    root.render(h(Panel,{project:{id:"project"}, session:{id:"talk"},connectors:[server],request,
      writable:true, canWrite:true, canProbe:true, onRefreshConnectors:()=>calls.push(["refresh",{}]),...props,...patch}));
    await settle();
  };
  const panel=()=>find("data-connectors-ssh-panel","true");
  const target=label=>find("aria-label",label) || panel().all().find(el=>el.tagName==="BUTTON" && el.textContent===label);
  const click=async label=>{const el=target(label); assert.ok(el,label); el.fire("click"); await settle();};
  const fill=async (label,value)=>{
    const el=target(label); assert.ok(el,label); el.value=value;
    el.fire(el.attrs.role==="combobox"?"change":"input"); await settle();
  };
  const ssh=()=>find("data-ssh-topology-card","true"), mcp=()=>find("data-mcp-topology-card","true");
  const newHost=async()=>{
    await click("新增 SSH 算力主机");
    await fill("SSH 主机别名","  backup  ");
    await fill("SSH 用户名","demo");
    await fill("SSH 主机地址",other.hostName);
  };
  await render();
  return {box,api,render,click,fill,target,newHost,ssh,mcp,log:op=>calls.filter(([k])=>k===op).map(([,args])=>args),
    submitHost:async(repeat=false)=>{const fire=ssh().all().find(x=>x.tagName==="FORM").events.submit;fire({preventDefault(){}});if(repeat)fire({preventDefault(){}});await settle();},
    submitMcp:async()=>{mcp().all().find(x=>x.tagName==="FORM").fire("submit");await settle();},
    alert:()=>find("role","alert")?.textContent};
}

test("one inventory read does not imply connectivity, and only a version-matched identity reply marks the host live",async t=>{
  const v=await setup(t);
  assert.equal(v.log("ssh-hosts").length,1);
  const active=()=>v.ssh().all().some(el=>el.className?.includes("sciauto-led-ok"));
  assert.equal(active(),false);
  v.api["ssh-identity"]=()=>({alias:host.alias,version:other.version,host:"wrong.invalid"});
  await v.click("测试连通 cluster");
  assert.match(v.alert(),/连通回执/);
  assert.equal(active(),false);
  v.api["ssh-identity"]=()=>({alias:host.alias,version:host.version,host:"real.invalid"});
  await v.click("测试连通 cluster");
  assert.equal(active(),true);
  assert.match(v.box.textContent,/real.invalid/);
  assert.deepEqual(v.log("ssh-identity")[1],{alias:host.alias,version:host.version,password:""});
});

test("a failed or malformed inventory is visible, can be retried and never masquerades as an empty list",async t=>{
  const v=await setup(t,{"ssh-hosts":()=>{throw Error("清单暂不可用");}});
  assert.match(v.box.textContent,/清单暂不可用/);
  assert.doesNotMatch(v.ssh().textContent,/暂无远程主机/);
  v.api["ssh-hosts"]=()=>({items:[{...host,version:""}]});
  await v.click("刷新 SSH 主机");
  assert.match(v.box.textContent,/主机清单不完整/);
  v.api["ssh-hosts"]=()=>({items:[]});
  await v.click("刷新 SSH 主机");
  assert.match(v.ssh().textContent,/暂无远程主机/);
});

test("read-only and probe capabilities disable mutation and invalidate already captured callbacks",async t=>{
  const v=await setup(t);
  const drop=v.target("移除主机 cluster").events.click, probe=v.target("探测工具清单 library").events.click;
  await v.render({writable:false});
  for(const label of ["移除主机 cluster","新增 SSH 算力主机","新增 MCP 连接器","测试连通 cluster","移除连接器 library","探测工具清单 library","查询"])
    assert.ok(!v.target(label)||v.target(label).disabled,label);
  drop({});probe({});await settle();
  assert.equal(v.log("drop-ssh").length+v.log("lab-resources").length,0);
  await v.render({canWrite:true,canProbe:false});
  assert.ok(v.target("新增 MCP 连接器"));
  assert.equal(v.target("探测工具清单 library"),undefined);
  await v.render({canWrite:false,canProbe:false,connectorStatus:"读取目录失败",connectors:[]});
  assert.match(v.mcp().textContent,/读取目录失败/);
  assert.doesNotMatch(v.mcp().textContent,/暂无连接器/);
});

test("connector registration preserves arguments containing whitespace and rejects mismatched configuration acknowledgements",async t=>{
  const v=await setup(t,{"put-connector":()=>null});
  await v.click("新增 MCP 连接器");
  await v.fill("新连接器名称"," lookup ");
  await v.fill("连接器启动命令","python");
  await v.fill("连接器启动参数",'["-m","lookup","file with spaces"]');
  await v.submitMcp();
  const expected={name:"lookup",config:{type:"stdio",command:"python",args:["-m","lookup","file with spaces"]}};
  assert.deepEqual(v.log("put-connector"),[{project:"project",version:null,entry:expected}]);
  assert.match(v.alert(),/登记回执/);
  assert.equal(v.target("新连接器名称").value," lookup ");
  assert.equal(v.log("refresh").length,0);
  v.api["put-connector"]=({entry})=>({...entry,version:server.version});
  await v.submitMcp();
  assert.equal(v.target("新连接器名称"),undefined);
  assert.equal(v.log("refresh").length,1);
});

test("probe shows string tool names for the current registration and clears results on version changes",async t=>{
  const v=await setup(t);
  await v.click("探测工具清单 library");
  assert.match(v.mcp().textContent,/find_paper.*read_paper/);
  assert.deepEqual(v.log("lab-resources")[0],{project:"project",op:"r15-mcp-tools",args:server});
  await v.render({connectors:[{...server,version:"4".repeat(32)}]});
  assert.doesNotMatch(v.mcp().textContent,/find_paper|read_paper/);
  await v.click("探测工具清单 library");
  assert.match(v.alert(),/探测回执/);
});

test("dynamic MCP is opt-in, sends only after explicit action and discards handlers on loss of access",async t=>{
  const v=await setup(t);
  const toggle="动态 MCP 工具调试台";
  assert.equal(v.target(toggle).attrs["aria-expanded"],"false");
  await v.click(toggle);
  assert.deepEqual(v.log("lab-resources"),[]);
  await v.click("加载工具 Schema");
  assert.deepEqual(v.log("lab-resources"),[{project:"project",op:"r15-mcp-tools",args:server}]);
  const call=v.target("调用所选 MCP 工具").events.click;
  await v.render({canProbe:false});
  call({});
  assert.equal(v.log("lab-resources").length,1);
  assert.ok(!v.target(toggle));
  await v.render({canWrite:false});
  assert.ok(!v.target(toggle));
  await v.render({writable:false});
  assert.ok(!v.target(toggle));
  await v.render({connectorStatus:"加载中"});
  assert.ok(!v.target(toggle));
  await v.render({project:null});
  assert.equal(v.target(toggle).attrs["aria-expanded"],"false");
  await v.click(toggle);
  await v.click("加载工具 Schema");
  await v.fill("MCP JSON 参数",'{"rows":0}');
  await v.click("调用所选 MCP 工具");
  assert.deepEqual(v.log("lab-resources").at(-1),{project:"",op:"r15-mcp-call",args:{...server,tool:"find_paper",arguments:{rows:0}}});
});

test("dynamic discovery updates the same connector readiness and clears it on refresh failure",async t=>{
  const v=await setup(t);
  await v.click("动态 MCP 工具调试台");
  await v.click("加载工具 Schema");
  assert.match(v.mcp().textContent,/2 tools/);
  v.api["lab-resources"]=()=>{throw Error("已离线");};
  await v.click("加载工具 Schema");
  assert.doesNotMatch(v.mcp().textContent,/2 tools|find_paper/);
  assert.match(v.mcp().textContent,/已离线/);
  assert.equal(v.log("lab-resources").length,2);
});

test("a card probe retires the old dynamic form immediately, even when the probe fails",async t=>{
  const v=await setup(t);
  await v.click("动态 MCP 工具调试台");
  await v.click("加载工具 Schema");
  const oldCall=v.target("调用所选 MCP 工具").events.click;
  const wait=Promise.withResolvers();
  v.api["lab-resources"]=()=>wait.promise;
  await v.click("探测工具清单 library");
  assert.ok(!v.target("调用所选 MCP 工具"));
  wait.reject(Error("offline"));await settle();
  assert.match(v.mcp().textContent,/未核验/);
  assert.ok(!v.target("调用所选 MCP 工具"));
  oldCall({});await settle();
  assert.equal(v.log("lab-resources").length,2);
  v.api["lab-resources"]=()=>catalogue;
  await v.click("加载工具 Schema");
  assert.ok(v.target("调用所选 MCP 工具"));
});

test("card and dynamic probes share one lock from the first click in either order",async t=>{
  const v=await setup(t);
  await v.click("动态 MCP 工具调试台");
  for(const fromCard of [true,false]){
    const wait=Promise.withResolvers(), count=v.log("lab-resources").length;
    v.api["lab-resources"]=()=>wait.promise;
    const card=v.target("探测工具清单 library").events.click, bench=v.target("加载工具 Schema").events.click;
    const [first,second]=fromCard?[card,bench]:[bench,card];
    first({});second({});await settle();
    assert.equal(v.log("lab-resources").length,count+1);
    assert.ok(v.target("探测工具清单 library").disabled);
    wait.resolve(catalogue);await settle();
    assert.match(v.mcp().textContent,/2 tools/);
  }
});

test("invalid ports are rejected without substituting 22, and one successful insert refreshes the host inventory only once",async t=>{
  const v=await setup(t);
  await v.newHost();
  await v.fill("SSH 端口","0");
  await v.submitHost();
  assert.equal(v.log("put-ssh").length,0);
  assert.match(v.alert(),/端口/);
  await v.fill("SSH 端口","2222");
  const next={...other,port:2222,note:""};
  v.api["ssh-hosts"]=()=>({items:[host,next]});
  v.api["put-ssh"]=()=>next;
  await v.submitHost(true);
  assert.deepEqual(v.log("put-ssh"),[{version:null,fields:{alias:"backup",hostName:other.hostName,user:"demo",port:2222,note:""}}]);
  assert.equal(v.log("ssh-hosts").length,2);
  assert.equal(v.target("SSH 主机别名"),undefined);
  assert.match(v.ssh().textContent,/backup/);
});

test("preflight requires node and partition, then reports verified evidence for the selected host",async t=>{
  const v=await setup(t);
  await v.click("查询");
  assert.equal(v.log("lab-resources").length,0);
  await v.fill("Slurm 计算节点","gpu03");
  await v.fill("Slurm 分区名","batch");
  await v.click("查询");
  assert.deepEqual(v.log("lab-resources"),[{op:"r15-slurm-action",project:"project",args:{
    alias:host.alias,version:host.version,chat:"talk",slurmOp:"preflight",node:"gpu03",partition:"batch"}}]);
  assert.match(v.ssh().textContent,/已核验/);
  assert.match(v.ssh().textContent,/gpu03/);
  await v.fill("Slurm 分区名","other");
  assert.doesNotMatch(v.ssh().textContent,/已核验/);
});

test("status uses the supported operation and distinguishes old state, verified state and no job",async t=>{
  const v=await setup(t,{"lab-resources":()=>({state:"not-submitted",schedulerVerified:false})});
  await v.fill("选择 Slurm 查询动作","status");
  await v.click("查询");
  assert.deepEqual(v.log("lab-resources")[0].args,{alias:host.alias,version:host.version,chat:"talk",slurmOp:"status",job:""});
  assert.match(v.ssh().textContent,/暂无.*作业/);
  await v.fill("Slurm 作业号","125");
  v.api["lab-resources"]=()=>({state:"RUNNING",schedulerVerified:false,jobId:"125"});
  await v.click("查询");
  assert.match(v.ssh().textContent,/未核验/);
  v.api["lab-resources"]=()=>({state:"RUNNING",schedulerVerified:true,jobId:"125",statusSource:"sacct"});
  await v.click("查询");
  assert.match(v.ssh().textContent,/已核验/);
  assert.match(v.ssh().textContent,/RUNNING/);
  v.api["lab-resources"]=()=>({state:"RUNNING",schedulerVerified:true,jobId:"126"});
  await v.click("查询");
  assert.match(v.alert(),/作业号/);
  assert.doesNotMatch(v.ssh().textContent,/RUNNING/);
});

test("session history is marked as local, cannot masquerade as verified and can query one selected job",async t=>{
  const history={source:"session-history",schedulerVerified:false,jobs:[{jobId:"711",state:"PENDING",observedAt:1700000000000}]};
  const v=await setup(t,{"lab-resources":()=>history});
  await v.fill("选择 Slurm 查询动作","queue");
  await v.click("查询");
  assert.deepEqual(v.log("lab-resources")[0].args,{alias:host.alias,version:host.version,chat:"talk",slurmOp:"queue"});
  assert.match(v.ssh().textContent,/本会话.*未实时核验.*711.*PENDING/);
  v.api["lab-resources"]=()=>({state:"COMPLETED",jobId:"711",schedulerVerified:true});
  await v.click("核对作业 711");
  assert.equal(v.log("lab-resources")[1].args.job,"711");
  assert.equal(v.log("lab-resources")[1].args.slurmOp,"status");
  assert.match(v.ssh().textContent,/COMPLETED/);
  await v.fill("选择 Slurm 查询动作","queue");
  for(const reply of [{...history,schedulerVerified:true},{...history,source:"other"},{...history,jobs:[{jobId:"711"}]}]){
    v.api["lab-resources"]=()=>reply;
    await v.click("查询");
    assert.match(v.alert(),/作业记录/);
    assert.doesNotMatch(v.ssh().textContent,/PENDING|COMPLETED/);
  }
  v.api["lab-resources"]=()=>({...history,jobs:[]});
  await v.click("查询");
  assert.match(v.ssh().textContent,/暂无作业记录/);
});

test("a host removed after a query cannot lend its result or alias to the next profile",async t=>{
  const v=await setup(t,{"ssh-hosts":()=>({items:[host,other]})});
  await v.fill("选择 Slurm 查询动作","status");
  v.api["lab-resources"]=()=>({state:"RUNNING",schedulerVerified:true,jobId:"113"});
  await v.click("查询");
  assert.match(v.ssh().textContent,/RUNNING/);
  v.api["ssh-hosts"]=()=>({items:[other]});
  await v.click("移除主机 cluster");
  assert.deepEqual(v.log("drop-ssh"),[{alias:host.alias,version:host.version}]);
  assert.doesNotMatch(v.ssh().textContent,/RUNNING/);
  await v.click("查询");
  assert.equal(v.log("lab-resources").at(-1).args.alias,other.alias);
});

test("a mismatched preflight, failed proof and invalid status payload never show verified success",async t=>{
  const v=await setup(t);
  await v.fill("Slurm 计算节点","gpu03");
  await v.fill("Slurm 分区名","batch");
  for(const reply of [null,{...preflight,schedulerVerified:null},{...preflight,idleCheck:{...preflight.idleCheck,node:"another"}},{...preflight,directory:""}]){
    v.api["lab-resources"]=()=>reply;
    await v.click("查询");
    assert.match(v.alert(),/回执/);
    assert.doesNotMatch(v.ssh().textContent,/查询时已核验/);
  }
  await v.fill("选择 Slurm 查询动作","status");
  await v.fill("Slurm 作业号","123,456");
  await v.click("查询");
  assert.match(v.alert(),/有效作业号/);
  assert.equal(v.log("lab-resources").length,4);
  await v.fill("Slurm 作业号","");
  v.api["lab-resources"]=()=>({state:"submission-unknown",schedulerVerified:false});
  await v.click("查询");
  assert.match(v.ssh().textContent,/未核验.*submission-unknown/);
});

test("incomplete host registrations and deletions never erase form input or refresh a stale inventory",async t=>{
  const v=await setup(t,{"put-ssh":()=>host,"drop-ssh":()=>null,"drop-connector":()=>({removed:false})});
  await v.newHost();
  await v.submitHost();
  assert.match(v.alert(),/保存回执/);
  assert.equal(v.target("SSH 主机别名").value.trim(),"backup");
  await v.click("移除主机 cluster");
  assert.match(v.alert(),/确认主机已移除/);
  await v.click("移除连接器 library");
  assert.match(v.alert(),/确认连接器已移除/);
  assert.equal(v.log("refresh").length,0);
  assert.equal(v.log("ssh-hosts").length,1);
});

test("a late probe cannot reach a different project or a replacement connector",async t=>{
  const slow=Promise.withResolvers();
  const v=await setup(t,{"lab-resources":()=>slow.promise});
  const probe=v.target("探测工具清单 library").events.click;
  probe({});probe({});
  await settle();
  assert.equal(v.log("lab-resources").length,1);
  await v.render({project:{id:"another"}});
  slow.resolve(catalogue);
  await settle();
  assert.equal(v.log("refresh").length,0);
  assert.doesNotMatch(v.box.textContent,/find_paper|已就绪/);
});

test("a query from the previous conversation cannot overwrite the current state",async t=>{
  const slow=Promise.withResolvers(), v=await setup(t,{"lab-resources":()=>slow.promise});
  await v.fill("选择 Slurm 查询动作","status");
  await v.click("查询");
  await v.render({session:{id:"talk2"}});
  v.api["lab-resources"]=()=>({state:"not-submitted",schedulerVerified:false});
  await v.click("查询");
  slow.resolve({state:"RUNNING",schedulerVerified:true,jobId:"25"});
  await settle();
  assert.match(v.ssh().textContent,/暂无.*作业/);
  assert.doesNotMatch(v.ssh().textContent,/RUNNING/);
  assert.equal(v.log("lab-resources")[1].args.chat,"talk2");
});

test("connector drafts survive invalid argument syntax and are cleared after a verified write even when refresh fails",async t=>{
  const v=await setup(t,{},{onRefreshConnectors:async()=>{throw Error("暂不可用");}});
  await v.click("新增 MCP 连接器");
  await v.fill("新连接器名称","lookup");
  await v.fill("连接器启动命令","python");
  for(const raw of ['["x"', '[1]']){
    await v.fill("连接器启动参数",raw);
    await v.submitMcp();
    assert.match(v.alert(),/JSON/);
  }
  assert.equal(v.log("put-connector").length,0);
  await v.fill("连接器启动参数","-m  lookup");
  await v.submitMcp();
  assert.deepEqual(v.log("put-connector")[0].entry.config.args,["-m","lookup"]);
  assert.match(v.alert(),/已登记.*目录刷新失败/);
  assert.equal(v.target("新连接器名称"),undefined);
});

test("a previously complete catalog must not look ready after a failed probe or stale server snapshot",async t=>{
  const c={...server,catalogue:{status:"complete",lastComplete:catalogue}};
  const v=await setup(t,{}, {connectors:[c]});
  const active=()=>v.mcp().all().some(el=>el.className?.includes("sciauto-led-ok"));
  assert.equal(active(),true);
  await v.click("探测工具清单 library");
  v.api["lab-resources"]=()=>{throw Error("连接断开");};
  await v.click("探测工具清单 library");
  assert.equal(active(),false);
  assert.doesNotMatch(v.mcp().textContent,/find_paper/);
  const stale={...server,catalogue:{status:"stale",lastComplete:catalogue}};
  await v.render({connectors:[stale]});
  assert.equal(active(),false);
  assert.match(v.mcp().textContent,/stale/);
});

test("a connector removal refreshes once and preserves the server's cleanup warning",async t=>{
  const v=await setup(t,{"drop-connector":()=>({removed:true,cleanupPending:true})});
  await v.click("移除连接器 library");
  assert.deepEqual(v.log("drop-connector"),[{project:"project",...server}]);
  assert.equal(v.log("refresh").length,1);
  assert.match(v.alert(),/清理/);
});

test("project and conversation are required before a Slurm query, and old host listings cannot overwrite a new project",async t=>{
  const slow=Promise.withResolvers();
  const v=await setup(t,{"ssh-hosts":()=>slow.promise});
  v.api["ssh-hosts"]=()=>({items:[other]});
  await v.render({project:{id:"another"},session:null});
  slow.resolve({items:[host]});
  await settle();
  assert.match(v.ssh().textContent,/backup/);
  assert.doesNotMatch(v.ssh().textContent,/cluster/);
  assert.equal(v.target("查询"),undefined);
  await v.render({project:null,session:null});
  assert.equal(v.target("查询"),undefined);
});

test("job status cannot claim that an unsubmitted or unidentified job has been verified",async t=>{
  const v=await setup(t);
  await v.fill("选择 Slurm 查询动作","status");
  for (const state of ["not-submitted","submission-unknown"]) {
    v.api["lab-resources"]=()=>({state,jobId:"42",schedulerVerified:true});
    await v.click("查询");
    assert.ok(v.alert());
    assert.doesNotMatch(v.ssh().textContent,/查询时已核验/);
  }
});

test("a backend refresh marking the same registration stale retires its locally probed readiness",async t=>{
  const v=await setup(t);
  await v.click("探测工具清单 library");
  assert.match(v.mcp().textContent,/find_paper/);
  await v.render({connectors:[{...server,catalogue:{status:"stale",lastComplete:catalogue}}]});
  assert.match(v.mcp().textContent,/stale/);
  assert.doesNotMatch(v.mcp().textContent,/find_paper/);
});

test("preflight cannot display a status from an unrelated or inconsistent response",async t=>{
  const v=await setup(t);
  await v.fill("Slurm 计算节点","gpu03");
  await v.fill("Slurm 分区名","batch");
  for(const reply of [{...preflight,state:"RUNNING"},{...preflight,source:"session-history",jobs:[]}]){
    v.api["lab-resources"]=()=>reply;
    await v.click("查询");
    assert.match(v.alert(),/回执/);
    assert.doesNotMatch(v.ssh().textContent,/查询时已核验|本会话作业记录/);
  }
});

test("a parent inventory reload while registering does not restore an acknowledged draft",async t=>{
  let v;
  const reload=async()=>{
    await v.render({canWrite:false,canProbe:false,connectors:[],connectorStatus:"加载中"});
    await v.render({connectors:[server,{name:"lookup",version:"7".repeat(32)}]});
  };
  v=await setup(t,{},{onRefreshConnectors:reload});
  await v.click("新增 MCP 连接器");
  await v.fill("新连接器名称","lookup");
  await v.fill("连接器启动命令","python");
  await v.submitMcp();
  await settle();await settle();
  assert.equal(!!v.target("新连接器名称"),false);
});
test("a parent inventory reload after a probe renders the resulting server catalogue",async t=>{
  let v;
  const reload=async()=>{
    await v.render({canWrite:false,canProbe:false,connectors:[],connectorStatus:"加载中"});
    await v.render({connectors:[{...server,catalogue:{status:"complete",lastComplete:catalogue}}]});
  };
  v=await setup(t,{},{onRefreshConnectors:reload});
  await v.click("探测工具清单 library");
  await settle();await settle();
  assert.match(v.mcp().textContent,/find_paper/);
});
