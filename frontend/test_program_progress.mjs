import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{MissionAndAutomationsHub},{InlineWorkflowsPanel,DagTopologyGraph}]=await loadShell(
  "../ui/mission-and-automations.js","../ui/dag-workflow.js");
const progress={nodeId:"sample",active:true,language:"python",completed:2,total:6,
  updatedAt:"2026-12-14T06:34:22Z",source:"staged"};
const target={project:{id:"p"},session:{id:"chat"}};
const settle=async()=>{await tick();await tick();};
const graph=(programProgress,status="running")=>({workflowId:"study",status,edges:[],nodes:[
  {id:"prepare",status:"done"},{id:"sample",status:status==="complete"?"done":status,programProgress}]});

function screen(t){
  const old=globalThis.document,doc=globalThis.document=new EventTarget();
  t.after(()=>{if(old)globalThis.document=old;else delete globalThis.document;});
  const timers=new Map(),schedule=globalThis.setTimeout,cancel=globalThis.clearTimeout;
  t.mock.method(globalThis,"setTimeout",(fn,ms,...args)=>{
    if(!ms)return schedule(fn,ms,...args);
    const token={};timers.set(token,fn);return token;
  });
  t.mock.method(globalThis,"clearTimeout",id=>{if(!timers.delete(id))cancel(id);});
  async function step(){
    for(const [id,fn] of [...timers])if(timers.delete(id))fn();
    await settle();
  }
  async function show(visible){
    doc.visibilityState=visible?"visible":"hidden";
    doc.dispatchEvent(new Event("visibilitychange"));await settle();
  }
  const ui=mount(t);
  return {...ui,step,show,timers,readout:()=>ui.find("data-program-progress","sample"),
    button:text=>ui.box.all().find(e=>e.tagName==="BUTTON"&&e.textContent.includes(text))};
}

test("mission cards update scoped batch progress without reloading rules, polling hidden views or replaying",async t=>{
  const v=screen(t),calls=[],opened=[],pending=Promise.withResolvers();
  const row={id:"dag:study",kind:"dag",projectId:"other",chatId:"c",workflowId:"study",
    status:"running",stepProgress:{done:1,total:4,label:"已完成 1/4"}};
  const state=programProgress=>({ok:true,summary:{},inbox:[],missions:[{...row,programProgress}]});
  const replies=[state(progress),pending.promise,state({...progress,completed:6,active:false,source:"checkpoint"})];
  const request=async(op,payload)=>{
    calls.push([op,payload.op]);
    return op==="mission-control"?replies.shift():{ok:true,items:[],templates:[]};
  };
  v.root.render(h(MissionAndAutomationsHub,{...target,request,subscribeEvents:()=>()=>{},
    onOpenWorkflow:(...keys)=>opened.push(keys)}));
  await settle();
  const card=v.find("data-mission-card","dag:study");
  assert.match(card.textContent,/已完成 1\/4 个节点.*Python 批次 2\/6.*暂存中/);
  assert.doesNotMatch(card.textContent,/可恢复/);
  await v.show(false);await v.step();
  assert.equal(calls.length,3);
  await v.show(true);await v.step();await v.step();
  assert.equal(calls.length,4);
  pending.resolve(state({...progress,completed:5}));await settle();
  assert.match(v.readout().textContent,/5\/6/);
  await v.step();await v.step();
  assert.match(v.readout().textContent,/6\/6.*已保存/);
  assert.deepEqual(calls.slice(3),Array(2).fill(["mission-control","snapshot"]));
  assert.equal(v.timers.size,0);
  v.button("查看流程").fire("click");
  assert.deepEqual(opened,[["other","c","study"]]);
});

test("a single execution remains pending across a slow start and a late read cannot overwrite its receipt",async t=>{
  const v=screen(t),ops=[],reads=[],run=Promise.withResolvers(),late=Promise.withResolvers();
  let status="ready";
  const results=[graph(null,"ready"),graph(null,"ready"),graph({language:"r",active:true,nodeId:"sample"}),
    graph({...progress,language:"r"}),late.promise];
  const request=async(_,{project,args})=>{
    if(args.action==="workflows-list")return {workflows:[{id:"study",workflowRevision:"r1",status,
      doneCount:status==="complete"?2:1,totalCount:2,pendingNodes:["sample"]}]};
    if(args.action==="workflow-node"){ops.push(args.nodeOp);return run.promise;}
    reads.push([project,args.chat,args.workflowId,args.action]);
    return results.shift();
  };
  v.root.render(h(InlineWorkflowsPanel,{...target,writable:true,request}));
  await settle();
  const start=v.button("运行就绪步骤");
  start.fire("click");start.fire("click");await settle();
  await v.step();await v.step();
  assert.match(v.readout().textContent,/R.*等待.*进度/);
  assert.ok(v.button("执行中")?.disabled);
  await v.step();
  assert.match(v.readout().textContent,/R 批次 2\/6.*暂存中/);
  assert.match(v.box.textContent,/已完成 1\/2 个节点/);
  assert.ok(v.find("aria-label","检视节点 sample"));
  await v.step();await v.step();
  assert.deepEqual(reads,Array(5).fill(["p","chat","study","workflow-topology"]));
  status="complete";
  run.resolve({ok:true,topology:graph({...progress,language:"r",completed:6,active:false,source:"checkpoint"},status)});
  await settle();
  late.resolve(graph(progress));await settle();await v.step();
  assert.match(v.box.textContent,/已完成 2\/2 个节点/);
  assert.match(v.find("data-dag-node","sample").textContent,/批次 6\/6/);
  assert.doesNotMatch(v.box.textContent,/暂存中|运行就绪步骤/);
  assert.equal(v.timers.size,0);
  assert.deepEqual(ops,["resume_workflow"]);
});

test("reopened workflow follows the active step with read-only requests until completion",async t=>{
  const v=screen(t),ops=[];
  let active=true;
  const request=async(_,{args})=>{
    ops.push(args.nodeOp||args.action);
    if(args.action==="workflows-list")return {workflows:[{id:"study",status:active?"running":"complete",
      doneCount:active?1:2,totalCount:2,workflowRevision:"rev"}]};
    if(args.nodeOp==="recover_checkpoint")return {ok:true,topology:graph(progress),recovery:{state:"active",restored:[]}};
    active=false;
    return graph({...progress,completed:6,active:false,source:"checkpoint"},"complete");
  };
  v.root.render(h(InlineWorkflowsPanel,{...target,writable:true,request}));
  await settle();
  assert.ok(v.readout());
  assert.doesNotMatch(v.box.textContent,/稍后刷新进度/);
  assert.ok(!v.button("刷新进度"));
  await v.step();await v.step();
  assert.deepEqual(ops,["workflows-list","recover_checkpoint","workflows-list","workflow-topology","workflows-list"]);
  assert.match(v.box.textContent,/已完成 2\/2 个节点/);
  assert.doesNotMatch(v.box.textContent,/仍在执行/);
  assert.equal(v.timers.size,0);
});

test("closing a read-only graph removes the visible timer and ignores in-flight progress",async t=>{
  const v=screen(t),late=Promise.withResolvers(),ops=[];
  const request=async(_,{args})=>{
    ops.push(args.action);
    if(args.action==="workflows-list")return {workflows:[{id:"study",status:"running"}]};
    return ops.length===2?graph(progress):late.promise;
  };
  v.root.render(h(InlineWorkflowsPanel,{...target,writable:false,request}));
  await settle();
  assert.ok(v.readout());
  await v.show(false);await v.step();
  assert.equal(ops.length,2);
  await v.show(true);
  v.root.render(null);await settle();
  late.resolve(graph(progress));await settle();await v.step();await v.show(true);
  assert.deepEqual(ops,["workflows-list","workflow-topology","workflow-topology"]);
  assert.equal(v.timers.size,0);
});

test("a malformed, unrelated or uncounted historical checkpoint never invents progress",async t=>{
  const v=screen(t);
  for(const patch of [{completed:7},{total:0,completed:0},{completed:2.5},{total:4.5},{nodeId:"wrong"},
    {nodeId:""},{language:"bad"},{completed:undefined},{total:1,completed:-1}]){
    v.root.render(h(DagTopologyGraph,{topology:graph({...progress,active:false,...patch},"complete")}));
    await settle();
    assert.doesNotMatch(v.box.textContent,/批次|暂存中/);
  }
});

test("an empty batch records zero without marking the staged sample recoverable",async t=>{
  const v=screen(t);
  v.root.render(h(DagTopologyGraph,{topology:graph({...progress,completed:0,total:1})}));
  await settle();
  assert.match(v.readout().textContent,/Python 批次 0\/1.*暂存中/);
  assert.doesNotMatch(v.box.textContent,/已保存|可恢复/);
});

test("a lost execution reply releases the button, keeps the error visible and never retries the write",async t=>{
  const v=screen(t),run=Promise.withResolvers(),writes=[];
  const request=async(_,{args})=>{
    if(args.action==="workflow-node"){writes.push(args.nodeOp);return run.promise;}
    if(args.action==="workflows-list")return {workflows:[{id:"study",status:"ready",workflowRevision:"v1"}]};
    return graph(null,"ready");
  };
  v.root.render(h(InlineWorkflowsPanel,{...target,writable:true,request}));
  await settle();
  v.button("运行就绪步骤").fire("click");
  await settle();
  run.reject(Error("无法确认执行结果"));
  await settle();await v.step();
  assert.match(v.box.textContent,/无法确认执行结果/);
  assert.ok(!v.button("运行就绪步骤").disabled);
  assert.equal(v.timers.size,0);
  assert.deepEqual(writes,["resume_workflow"]);
});

test("the latest graph takes priority over an older ready list, even before the first batch arrives",async t=>{
  const v=screen(t),writes=[];
  const request=async(_,{args})=>{
    if(args.action==="workflows-list")return {workflows:[{id:"study",status:"ready",workflowRevision:"old",pendingNodes:["x","y"]}]};
    if(args.action==="workflow-node"){writes.push(args.nodeOp);return {ok:true};}
    return graph(null);
  };
  v.root.render(h(InlineWorkflowsPanel,{...target,writable:true,request}));
  await settle();
  assert.equal(v.button("仅运行一批"),undefined);
  assert.equal(v.button("运行就绪步骤"),undefined);
  assert.ok(v.button("刷新进度"));
  assert.deepEqual(writes,[]);
});

test("an active run can be hidden without polling and survives a temporary service interruption",async t=>{
  const v=screen(t),snapshot=()=>({ok:true,inbox:[],summary:{},missions:[
    {id:"dag:study",kind:"dag",programProgress:progress,status:"running"}]});
  let reads=0;
  const request=async op=>{
    if(op!=="mission-control")return {ok:true,items:[],templates:[]};
    if(++reads===2)throw Error("offline");
    return snapshot();
  };
  v.root.render(h(MissionAndAutomationsHub,{...target,request,subscribeEvents:()=>()=>{}}));
  await settle();
  await v.step();
  assert.match(v.box.textContent,/批次进度暂未更新/);
  assert.match(v.readout().textContent,/2\/6/);
  await v.step();
  assert.doesNotMatch(v.box.textContent,/批次进度暂未更新/);
  v.box.all().filter(n=>n.attrs.role==="tab").at(-1).fire("click");
  await settle();await v.step();
  assert.equal(reads,3);
  assert.equal(v.timers.size,0);
});

test("a saved batch cannot hide a failed node diagnostic",async t=>{
  const v=screen(t);
  v.root.render(h(DagTopologyGraph,{topology:graph({...progress,active:false,source:"checkpoint"},"failed")}));
  await settle();
  assert.match(v.find("data-dag-node","sample").textContent,/失败/);
  assert.match(v.readout().textContent,/Python 批次 2\/6.*已保存/);
});
