import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ LiveMemoryCard }, { HindsightWorkspace, graphLayout }] =
  await loadShell("../ui/context-rail-ext.js?hs-visual", "workspaces/hindsight-workspace.js");
const bank="sciauto-"+"f".repeat(32);
const status={enabled:true,connected:true,port:8888,bank};
const graph={
  nodes:[{id:"n0",label:"样本 A",mentions:13},{id:"n1",label:"温度",mentions:4},
    {id:"n2",label:"<html>孤立点",mentions:2}],
  edges:[{source:"n1",target:"n0",weight:3}],totalEntities:15,totalEdges:10,truncated:true,
};
const view={graph,bank,port:8888,stats:{documents:3,facts:38,pending:2,failed:0},consoleAvailable:true};
function fixture(t) {
  const {box,root,find}=mount(t);
  const calls=[],answers={status,graph:view,enable:status,monitor:status};
  const request=async (route,packet)=>{
    assert.equal(route,"lab-resources");
    assert.equal(packet.op,"r12-memory-hindsight");
    const action=packet.args.action;
    assert.deepEqual(packet.args,{action});
    calls.push([packet.project,action]);
    if(answers[action] instanceof Error) throw answers[action];
    return answers[action];
  };
  const render=(pid="p1",manage=true)=>root.render(h(LiveMemoryCard,{
    project:{id:pid,name:"合成课题"},session:{id:"a"},writable:true,request,
    memory:{canManageHindsight:manage,directory:{entries:[]}},evolution:{},HindsightWorkspace
  }));
  const pick=id=>find("data-hindsight",id);
  const click=async id=>{ assert.ok(pick(id),id);pick(id).fire("click");await tick();await tick(); };
  render();
  return {box,pick,render,click,answers,calls,find};
}
test("graph opens on demand inside the rail and supports keyboard-accessible entity inspection",async t=>{
  const {box,pick,click,calls,find}=fixture(t);
  assert.equal(calls.length,0);
  await click("visualize");
  assert.deepEqual(calls,[["p1","status"],["p1","graph"]]);
  assert.ok(find("role","dialog"));
  assert.match(box.textContent,/合成课题/);
  assert.match(box.textContent,/SCIAutoMemory · 记忆图谱/);
  assert.match(pick("console").attrs.title,/SCIAutoMemory/);
  assert.doesNotMatch(box.textContent,/Hindsight/);
  assert.match(box.textContent,/3\s*\/\s*15/);
  assert.equal(pick("console").attrs.href,"http://127.0.0.1:9999/banks/"+bank+"?view=entities");
  assert.equal(pick("console").attrs.target,"_blank");
  assert.match(pick("console").attrs.rel,/noreferrer/);
  assert.ok(!box.all().some(el=>el.tagName==="IFRAME"||el.tagName==="HTML"));
  await click("entity-n0");
  assert.equal(pick("neighbor-n1").textContent.includes("温度"),true);
  assert.ok(!pick("neighbor-n2"));
  await click("neighbor-n1");
  assert.ok(pick("neighbor-n0"));
  await click("reset");
  pick("find").fire("input",{target:{value:"孤立"}});
  await tick();
  assert.ok(pick("entity-n2"));
  assert.ok(!pick("entity-n1"));
  assert.equal(calls.length,2);
  find("aria-label","关闭弹窗").fire("click");
  await tick();
  assert.ok(!find("role","dialog"));
});
test("disabled integration waits for deliberate activation, empty Bank never invents a graph",async t=>{
  const {box,pick,click,answers,calls}=fixture(t);
  answers.status={...status,enabled:false,connected:null};
  answers.graph={...view,stats:null,graph:{nodes:[],edges:[],totalEntities:0,totalEdges:0}};
  await click("visualize");
  assert.deepEqual(calls,[["p1","status"]]);
  assert.ok(!pick("console"));
  await click("visual-enable");
  assert.deepEqual(calls.slice(-2),[["p1","enable"],["p1","graph"]]);
  assert.match(box.textContent,/尚未建立/);
  assert.equal(pick("console").attrs.href,"http://127.0.0.1:9999/dashboard");
  assert.equal(pick("entity-n0"),undefined);
});
test("owner gate, stale responses and project change invalidate the displayed graph",async t=>{
  const {box,pick,click,answers,render,find}=fixture(t);
  render("other",false);
  assert.ok(!pick("visualize"));
  render();
  let done;
  answers.graph=new Promise(r=>{done=r});
  await click("visualize");
  render("p2");
  done(view);
  await tick();
  assert.ok(!find("role","dialog"));
  assert.ok(!box.textContent.includes("样本 A"));
  answers.graph={...view,bank:"sciauto-"+"b".repeat(32)};
  await click("visualize");
  assert.ok(!pick("console"));
  assert.ok(!pick("entity-n0"));
  assert.ok(find("role","alert"));
});
test("refresh refuses stale data on revocation or unavailable service, and can recover",async t=>{
  const {box,click,pick,answers}=fixture(t);
  answers.graph={...view,consoleAvailable:false};
  await click("visualize");
  assert.ok(pick("entity-n0"));
  assert.ok(!pick("console"));
  answers.graph=new Error("盲法保护中");
  await click("visual-refresh");
  assert.match(box.textContent,/盲法保护中/);
  assert.ok(!pick("entity-n0"));
  answers.graph={...view,graphUnavailable:true,graph:{nodes:[],edges:[],totalEntities:0,totalEdges:0}};
  await click("visual-refresh");
  assert.ok(pick("console"));
  assert.match(box.textContent,/图谱接口/);
});
test("layout is finite, stable and bounded without changing facts",()=>{
  for(const count of [1,6,80]){
    const rows=Array.from({length:count},(_,i)=>({id:"n"+i,label:"实体"+i,mentions:i*i}));
    const edges=rows.slice(1).map(n=>({source:"n0",target:n.id,weight:5}));
    const initial=JSON.stringify({rows,edges});
    const points=graphLayout(rows,edges);
    assert.deepEqual(points,graphLayout(rows,edges));
    assert.equal(points.length,count);
    if(count>1) assert.ok(Math.max(...points.map(p=>p.x))-Math.min(...points.map(p=>p.x))>370);
    assert.ok(points.every(p=>p.x>0&&p.x<800&&p.y>0&&p.y<480&&p.r>0));
    assert.equal(JSON.stringify({rows,edges}),initial);
  }
});
test("zoom and reset keep geometry available, detached management and untrusted ports stay isolated",async t=>{
  const {pick,click,answers,find,calls}=fixture(t);
  answers.status={...status,port:18888};
  answers.graph={...view,port:18888};
  await click("visualize");
  assert.ok(!pick("console"));
  await click("plus");
  assert.equal(pick("fit").textContent,"133%");
  find("data-entity","n1").fire("keydown",{key:"Enter",preventDefault(){}});
  await tick();
  assert.ok(pick("neighbor-n0"));
  await click("fit");
  assert.equal(pick("fit").textContent,"100%");
  answers.status={...status,enabled:false,connected:null};
  await click("visual-refresh");
  assert.ok(pick("visual-enable"));
  assert.ok(!pick("neighbor-n0"));
  assert.equal(calls.length,3);
});
