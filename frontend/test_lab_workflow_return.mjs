import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
const [{LabWorkflowWorkspace},{OpenWorkbenchApp}]=await loadShell("workspaces/lab-workspace.js","open-workbench.js");

async function missionFlow(t,{projectId="p",chatId="c",missing=false,wrongChat=false}={}){
  const ui=mount(t),reads=[],writes=[],chats=[];
  const target={projectId,chatId,workflowId:"second"};
  const card={...target,id:"dag:second",kind:"dag",status:"idle",workflowLabel:"可恢复",
    title:"温度校正",stepProgress:{done:2,total:4,label:"已完成 2/4"}};
  const initialSnapshot={activeProject:{id:"p",role:"owner",chats:[{id:"c"}]},session:{id:"c",messages:[]},
    catalog:{version:"v",items:[]}};
  async function customRequest(op,{project,chat,args}={}){
    if(op==="mission-control")return {ok:true,summary:{},missions:[card],inbox:[
      {...target,id:"gate",kind:"dag_breakpoint",title:"核对门禁",subKind:"human_gate"}]};
    if(op==="automations")return {ok:true,templates:[],items:[]};
    if(op==="open")return {id:project,role:"owner",chats:[{id:wrongChat?"other":chatId}]};
    if(op==="conversation"){chats.push(chat);return {id:chat,project,messages:[]};}
    if(args?.action==="workflow-node")writes.push(args.nodeOp);
    if(args?.action==="workflows-list"){
      reads.push([project,args.chat,"list"]);
      return {workflows:missing?[{id:"first"}]:[{id:"first"},{id:"second",objective:"温度校正",status:"ready",
        doneCount:2,totalCount:4,workflowRevision:"v2",pendingNodes:["a","b"]}]};
    }
    if(args?.action==="workflow-topology"){
      reads.push([project,args.chat,args.workflowId]);
      return {workflowId:args.workflowId,nodes:[{id:"b",status:"ready"}],edges:[]};
    }
    return {items:[],version:"1",content:""};
  }
  ui.root.render(h(OpenWorkbenchApp,{initialSnapshot,customRequest}));
  await tick();
  async function click(el){assert.ok(el,"missing control");el.fire("click");await tick();await tick();}
  return {...ui,reads,writes,chats,click,nav:surface=>click(ui.find("data-workspace-nav",surface)),
    open:()=>click(ui.find("data-open-workflow","second"))};
}

test("mission progress targets the named workflow despite a different lab subtab",async t=>{
  const v=await missionFlow(t);
  await v.nav("/lab");
  await v.click(v.find("data-lab-subtab","catalog"));
  v.reads.length=0;
  await v.nav("/mission-control");
  const card=v.find("data-mission-card","dag:second");
  assert.match(card.textContent,/可恢复.*已完成 2\/4/);
  assert.doesNotMatch(card.textContent,/打开会话/);
  assert.deepEqual(v.reads,[]);
  await v.click(card.all().find(el=>el.attrs["data-open-workflow"]==="second"));
  assert.deepEqual(v.reads,[["p","c","list"],["p","c","second"]]);
  assert.ok(v.find("aria-label","检视节点 b"));
  await v.nav("/mission-control");
  await v.nav("/lab");
  assert.equal(v.reads.at(-1)[2],"second");
  assert.deepEqual(v.writes,[]);
});

test("a workflow inbox link switches project and chat before reading any checkpoint",async t=>{
  const v=await missionFlow(t,{projectId:"q",chatId:"target"});
  await v.nav("/mission-control");
  await v.open();
  assert.deepEqual(v.reads,[["q","target","list"],["q","target","second"]]);
  assert.deepEqual(v.writes,[]);
});

for(const invalid of ["missing","wrongChat"]){
  test("a stale workflow link never falls back to a different flow or conversation: "+invalid,async t=>{
    const v=await missionFlow(t,{projectId:"q",chatId:"target",[invalid]:true});
    await v.nav("/mission-control");
    await v.open();
    assert.deepEqual(v.reads,invalid==="missing"?[["q","target","list"]]:[]);
    assert.ok(!v.chats.includes("other"));
    assert.match(v.box.textContent,invalid==="missing"?/刷新清单/:/原会话/);
    assert.deepEqual(v.writes,[]);
  });
}

async function lab(t,create,nodes=[{id:"step",status:"ready"}]){
  const {root,box,find}=mount(t),view={},jobs=[],refreshes=[],reads=[];
  const workflows=[{id:"first"},{id:"second"}];
  async function request(op,{args}){
    if(op!=="lab-resources")return {};
    switch(args.action){
      case "workflows-list":return {workflows:[...workflows]};
      case "workflow-topology":reads.push(args.workflowId);return {workflowId:args.workflowId,nodes,edges:[]};
      case "workflow-create":{
        jobs.push(args);
        const result=await create(args);
        if(result.workflowId===args.workflowId)workflows.push({id:result.workflowId});
        return result;
      }
      case "workflow-node":jobs.push(args);return {ok:true};
    }
  }
  async function draw(extra={}){
    root.render(h(LabWorkflowWorkspace,{project:{id:"p"},session:{id:"c"},writable:true,request,view,
      onRefreshSession:()=>refreshes.push("c"),...extra}));
    await tick();
  }
  const label=name=>find("aria-label",name);
  const button=text=>box.all().find(n=>n.tagName==="BUTTON"&&n.textContent===text);
  async function fire(el,event="click"){assert.ok(el,event);el.fire(event);await tick();}
  async function type(name,value,event="input"){const el=label(name);assert.ok(el,name);el.value=value;await fire(el,event);}
  async function form(){
    await fire(label("新建工作流"));
    for(const name of ["配置文件","数据路径","预实验输出","正式输出","预实验脚本","正式实验脚本"])await type(name,"private "+name);
  }
  async function leave(){root.render(null);await tick();}
  await draw();
  return {box,find,label,button,fire,type,form,draw,leave,jobs,reads,refreshes,workflows};
}

test("lab goals only retry an eligible export, and an old receipt cannot refresh a clone",async t=>{
  const v=await lab(t),calls=[],pending=Promise.withResolvers();
  const draw=(id,retryExport)=>v.draw({project:{id},session:{id:"c",project:id},
    goals:[{id:"g",objective:"合成分析",status:"failed",retryExport,availableActions:["resume"]}],
    request:async(op,args)=>{
      if(op!=="resume-goal")return {workflows:[]};
      calls.push(args);
      if(calls.length===1)return pending.promise;
      if(calls.length===2)throw Error("offline");
      return {id:"g",status:"accepted"};
    }});
  await draw("p",false);
  assert.ok(!v.button("重试导出")&&!v.label("继续执行工作流"));
  await draw("p",true);
  await v.fire(v.button("重试导出"));
  await draw("q",true);
  pending.resolve({id:"g",status:"accepted"});await tick();
  assert.deepEqual(v.refreshes,[]);
  await v.fire(v.button("重试导出"));
  assert.match(v.box.textContent,/未确认操作结果/);
  assert.ok(!v.button("重试导出"));
  await v.fire(v.button("刷新目标状态"));
  assert.equal(calls.length,2);
  await v.fire(v.button("重试导出"));
  assert.deepEqual(v.refreshes,["c","c"]);
  assert.deepEqual(calls,["p","q","q"].map(project=>({project,chat:"c",goal:"g"})));
});

test("losing the selected workflow during reconciliation never recovers its neighbour",async t=>{
  const ui=mount(t),calls=[];
  const row=id=>({id,status:"running",workflowRevision:"r1"});
  let rows=[row("first"),row("second")];
  const request=async(_,{args})=>{
    if(args?.action==="workflows-list")return {workflows:rows};
    if(args?.workflowId){
      calls.push([args.workflowId,args.nodeOp]);
      rows=[row("first")];
      return {ok:true,recovery:{state:"changed",restored:[]},topology:{nodes:[],edges:[]}};
    }
    return {};
  };
  ui.root.render(h(LabWorkflowWorkspace,{project:{id:"p"},session:{id:"c"},writable:true,request,
    target:{projectId:"p",chatId:"c",workflowId:"second"}}));
  await tick();await tick();
  assert.deepEqual(calls,[["second","recover_checkpoint"]]);
  assert.match(ui.box.textContent,/刷新清单/);
});

test("reopening the lab during a pilot shares its pending receipt; retry after a lost reply keeps the original intent",async t=>{
  const wait=Promise.withResolvers();
  let first=true;
  const v=await lab(t,args=>{
    if(first){first=false;return wait.promise;}
    return {ok:true,workflowId:args.workflowId};
  });
  await v.form();
  await v.fire(v.button("启动预实验"));
  await v.leave();await v.draw();
  assert.ok(v.label("预实验脚本")?.disabled);
  await v.fire(v.button("提交中…"));
  assert.equal(v.jobs.length,1);
  wait.reject(Error("lost response"));await tick();
  assert.match(v.box.textContent,/lost response/);
  await v.leave();await v.draw();
  assert.equal(v.label("预实验脚本").value,"private 预实验脚本");
  assert.equal(v.jobs.length,1);
  await v.fire(v.button("启动预实验"));
  assert.equal(v.jobs.length,2);
  assert.deepEqual(v.jobs[0],v.jobs[1]);
  assert.equal(v.reads.at(-1),v.jobs[0].workflowId);
  assert.equal(v.label("预实验脚本"),undefined);
  assert.equal(v.refreshes.length,1);
});

test("a completed pilot during navigation restores the exact workflow without refreshing a hidden session",async t=>{
  const wait=Promise.withResolvers();
  const v=await lab(t,()=>wait.promise);
  await v.form();await v.fire(v.button("启动预实验"));
  await v.leave();
  wait.resolve({ok:false,workflowId:v.jobs[0].workflowId});await tick();
  assert.equal(v.refreshes.length,0);
  await v.draw();
  assert.match(v.box.textContent,/预实验未完成/);
  assert.equal(v.reads.at(-1),v.jobs[0].workflowId);
  assert.equal(v.jobs.length,1);
});

test("returning to the lab restores the subtab, selected workflow and unsaved node without a write",async t=>{
  const v=await lab(t);
  await v.type("选择实验工作流","second","change");
  await v.fire(v.button("+ 新增节点"));
  await v.type("节点标题","unsaved");
  await v.fire(v.find("data-lab-subtab","catalog"));
  await v.leave();await v.draw();
  assert.equal(v.label("选择实验工作流"),undefined);
  await v.fire(v.find("data-lab-subtab","dag"));
  assert.equal(v.label("节点标题")?.value,"unsaved");
  assert.deepEqual(v.reads,["first","second","second"]);
  assert.equal(v.jobs.length,0);
  await v.leave();
  v.workflows.pop();
  await v.draw();
  assert.equal(v.reads.at(-1),"first");
  assert.equal(v.label("节点标题"),undefined);
});

test("closed workflow forms stay collapsed, and new conversations, projects and roles cannot see their contents",async t=>{
  const v=await lab(t);
  await v.form();
  await v.fire(v.label("收起新建流程"));
  await v.leave();await v.draw();
  await v.fire(v.label("新建工作流"));
  assert.equal(v.label("预实验脚本").value,"private 预实验脚本");
  for(const change of [{session:{id:"new"}},{project:{id:"other"}},{project:{id:"p",role:"reader"},writable:false}]){
    await v.draw(change);
    assert.equal(v.label("预实验脚本"),undefined);
    await v.draw();
    await v.fire(v.label("新建工作流"));
    assert.equal(v.label("预实验脚本").value,"");
    await v.type("预实验脚本","private");
  }
});

test("status shortcuts cycle failed, stale and gated nodes without retrying or approving them",async t=>{
  const v=await lab(t,null,["done","failed","failed","stale","awaiting_human_gate"].map((status,i)=>({id:"n"+i,status})));
  assert.ok(v.find("data-dag-gate-controller","n4"));
  await v.fire(v.label("定位失败节点"));
  assert.ok(v.label("检视节点 n1"));
  await v.fire(v.label("定位失败节点"));
  assert.ok(v.label("检视节点 n2"));
  await v.fire(v.label("定位待重算节点"));
  assert.ok(v.label("检视节点 n3"));
  await v.fire(v.label("定位待确认节点"));
  assert.ok(v.find("data-dag-gate-controller","n4"));
  assert.equal(v.jobs.length,0);
});

test("the first failure is selected by default, without a write or an undefined node title",async t=>{
  const v=await lab(t,null,[{id:"before",status:"done"},{id:"broken",status:"failed"}]);
  assert.ok(v.label("检视节点 broken"));
  assert.doesNotMatch(v.box.textContent,/undefined/);
  assert.equal(v.jobs.length,0);
});

test("status shortcuts keep the first node active when only downstream outputs are stale",async t=>{
  const v=await lab(t,null,[{id:"one",status:"done"},{id:"two",status:"stale"}]);
  assert.ok(v.label("检视节点 one"));
  await v.fire(v.label("定位待重算节点"));
  assert.ok(v.label("检视节点 two"));
  assert.equal(v.jobs.length,0);
});

test("unpositioned nodes remain distinct and attention shortcuts reveal offscreen targets",async t=>{
  const nodes=[{id:"A",layer:0,status:"done"},{id:"B",layer:0,status:"done"},
    {id:"C",layer:3,status:"failed",row:2},{id:"D",layer:4,status:"stale",x:924,y:90}];
  const v=await lab(t,null,nodes);
  const rendered=nodes.map(n=>v.find("data-dag-node",n.id));
  assert.equal(new Set(rendered.map(el=>el.attrs.transform)).size,4);
  assert.equal(rendered[3].attrs.transform,"translate(924, 90)");
  const graph=v.label("目标 DAG 拓扑有向图");
  assert.ok(Number(graph.attrs.height)>=224);
  let visible=false;
  rendered[3].scrollIntoView=opts=>{visible=opts.inline==="nearest";};
  await v.fire(v.label("定位待重算节点"));
  assert.ok(visible);
  assert.equal(v.jobs.length,0);
});
