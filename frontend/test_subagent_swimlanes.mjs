import { test } from "node:test";
import assert from "node:assert/strict";
import { h, mount, loadShell, tick } from "./tests/shell_dom.mjs";

const [{SubagentSwimlanesPanel:Panel,subscribeLanes,ProjectSettings},{LiveAgentsCard:Card}] =
  await loadShell("subagents-open.js","../ui/context-rail-ext.js");
const lane = {childId:"child",role:"审稿人",status:"running",liveText:"核对中"};
const snapshot = (lanes=[lane],jobId="job") => ({swimlanes:{jobId,lanes}});
const pending = () => Promise.withResolvers();

async function render(t, reply=()=>snapshot(), props={}, Component=Panel) {
  const ui=mount(t), calls=[];
  const request=async (name,packet,signal)=>{
    calls.push({name,...packet,signal});
    return reply(packet.args,signal);
  };
  const initial=Component===Panel ? {project:"p",chat:"c"} : {project:{id:"p"},session:{id:"c"}};
  const options={...initial,request,writable:true,...props};
  async function show(changes) {
    Object.assign(options,changes);
    ui.root.render(h(Component,options));
    await tick();
  }
  await show();
  const button=text=>ui.box.all().find(el=>el.tagName==="BUTTON" && el.textContent===text);
  const click=async text=>{button(text).fire("click");await tick();};
  const input=()=>ui.box.all().find(el=>el.tagName==="INPUT");
  async function type(value) {input().value=value;input().fire("input");await tick();}
  return {...ui,show,calls,input,type,button,click};
}

test("project settings fetch real profile names once, without watching a phantom chat",async t=>{
  const ui=await render(t,()=>({...snapshot([]),profiles:[{name:"复算专家",evidencePolicy:"核验数据表"}]}),{},ProjectSettings);
  assert.match(ui.box.textContent,/复算专家/);
  assert.equal(ui.find("title","核验数据表").textContent,"复算专家");
  assert.equal(ui.calls.length,1);
  assert.deepEqual(ui.calls[0].args,{action:"list"});
  ui.root.unmount();
  assert.equal(ui.calls[0].signal.aborted,true);
});

test("scope changes clear results immediately and release the old read",async t=>{
  const next=pending();
  const ui=await render(t,a=>a.chat==="c"?snapshot():next.promise);
  assert.match(ui.box.textContent,/核对中/);
  await ui.show({chat:"other"});
  assert.doesNotMatch(ui.box.textContent,/核对中/);
  assert.match(ui.box.textContent,/正在读取/);
  assert.equal(ui.calls[0].signal.aborted,true);
  await ui.show({project:""});
  next.resolve(snapshot());await tick();
  assert.equal(ui.box.textContent,"");
});

test("read failure offers a real retry and never reports an invalid result as idle",async t=>{
  let i=0;
  const ui=await render(t,()=>[null,{unchanged:true},snapshot([])][i++],{compactWhenIdle:true});
  assert.ok(ui.find("role","alert"));
  await ui.click("重试");
  assert.ok(ui.find("role","alert"));
  await ui.click("重试");
  assert.equal(ui.box.textContent,"");
});

test("queued lanes allow exactly one scoped steer, preserve other drafts and require a matching receipt",async t=>{
  const hold=pending(), second={...lane,status:"queued",childId:"next",role:"校对"};
  let attempts=0;
  const ui=await render(t,a=>a.action==="list"?snapshot([lane,second]):
    ++attempts===1?hold.promise:{ok:true,jobId:"job",target:"child",queued:1});
  const other=ui.find("aria-label","校对 纠偏指令");
  other.value="保留";other.fire("input");await tick();
  await ui.type("  ");
  ui.button("纠偏").fire("click");assert.equal(ui.calls.length,1);
  await ui.type("  核验行号  ");
  const send=ui.button("纠偏");
  send.fire("click");send.fire("click");await tick();
  assert.equal(ui.calls.length,2);
  const call=ui.calls[1];
  assert.equal(call.name,"lab-resources");
  assert.equal(call.project,"p");
  assert.equal(call.op,"r12-subagent-control");
  assert.deepEqual(call.args,{action:"steer",chat:"c",jobId:"job",target:"child",instruction:"核验行号"});
  hold.resolve({ok:true,jobId:"old",target:"child"});await tick();
  assert.ok(ui.find("role","alert"));
  assert.equal(ui.input().value.trim(),"核验行号");
  await ui.click("纠偏");
  assert.equal(ui.input().value,"");
  assert.equal(ui.find("aria-label","校对 纠偏指令").value,"保留");
});

test("stop never sends a private draft, and the resulting snapshot closes the controls",async t=>{
  let stopped=false;
  const ui=await render(t,a=>{
    if(a.action==="list")return snapshot(stopped?[{...lane,status:"stopped"}]:[lane]);
    stopped=true;return {ok:true,jobId:"job",stoppedTarget:"child"};
  });
  await ui.type("未提交的想法");
  await ui.click("停止此路");await tick();
  assert.deepEqual(ui.calls[1].args,{action:"stop",jobId:"job",chat:"c",target:"child"});
  assert.equal(ui.input(),undefined);
  assert.equal(ui.find("data-lanes-state","history").tagName,"DETAILS");
});

test("readers and snapshots without a job can see progress but cannot mutate it",async t=>{
  const ui=await render(t,a=>a.chat==="c"?snapshot():{lanes:[lane]},{writable:false});
  assert.match(ui.box.textContent,/核对中/);
  assert.equal(ui.input(),undefined);
  await ui.show({chat:"other",writable:true});
  assert.match(ui.box.textContent,/核对中/);
  assert.equal(ui.button("停止此路"),undefined);
});

test("expanded lanes show stalls and source-level evidence without losing the hidden draft",async t=>{
  const rows=Array.from({length:9},(_,i)=>({...lane,childId:String(i),role:"专家"+i}));
  rows[8]={...rows[8],stallDetected:true,stallReason:"进度停滞",steerNotice:"已接收",eventLogError:"磁盘只读"};
  const source={childId:"0",role:"专家0",stance:"support",original:"证据原文",evidence:"实验表",locator:"L12"};
  const entry={roles:["专家0","专家1"],statement:"样本量",sources:[source]};
  const ui=await render(t,()=>({...snapshot(rows),matrix:{agreements:[entry],disagreements:[entry],uniqueFindings:[{...source,statement:"补充"}]}}));
  assert.equal(ui.find("data-lane","8"),undefined);
  await ui.click("展开全部 9 项任务");
  assert.match(ui.box.textContent,/磁盘只读.*已接收.*进度停滞/);
  const hidden=ui.find("aria-label","专家8 纠偏指令");
  hidden.value="记录";hidden.fire("input");await tick();
  await ui.click("收起子任务");await ui.click("展开全部 9 项任务");
  assert.equal(ui.find("aria-label","专家8 纠偏指令").value,"记录");
  assert.match(ui.box.textContent,/共识 · 专家0、专家1.*分歧 · .*独立意见 · /);
  assert.match(ui.find("data-source-child","0").textContent,/实验表.*L12.*证据原文/);
});

test("a later read cannot expose a previous chat's transcript or data",async t=>{
  const hold=pending(), next=pending();
  const ui=await render(t,a=>a.chat==="other"?next.promise:a.action==="list"?snapshot():hold.promise,{},Card);
  await ui.click("轨迹");
  const read=ui.calls.at(-1);
  assert.equal(read.args.childId,"child");
  await ui.show({session:{id:"other"}});
  hold.resolve({childId:"child",messages:[{role:"user",content:"旧轨迹"}]});await tick();
  assert.doesNotMatch(ui.box.textContent,/旧轨迹|核对中/);
  assert.equal(read.signal.aborted,true);
});

test("a lane and inspector coalesce wakeups while reading and dispose on the last unsubscribe",async t=>{
  const win=new EventTarget();
  globalThis.window=win;t.after(()=>delete globalThis.window);
  const calls=[], seen=[];
  const request=(_,payload,signal)=>{
    const gate=pending();calls.push({...payload,...gate,signal});return gate.promise;
  };
  const leave=subscribeLanes(request,"p","c",x=>seen.push(x));
  const leave2=subscribeLanes(request,"p","c",x=>seen.push(x));
  t.after(()=>{leave();leave2();});
  for(let i=0;i<8;i++)win.dispatchEvent(new Event("sciauto-context-updated"));
  assert.equal(calls.length,1);
  calls[0].resolve(snapshot());await tick();await tick();
  assert.equal(seen.length,2);
  assert.equal(calls.length,2);
  leave();leave();assert.equal(calls[1].signal.aborted,false);
  leave2();assert.equal(calls[1].signal.aborted,true);
  calls[1].resolve(snapshot([]));await tick();
  assert.equal(seen.length,2);
});

test("new job resets draft, late action receipt cannot affect the next job",async t=>{
  const action=pending(), next=pending();
  let revision=0;
  const ui=await render(t,a=>a.action!=="list"?action.promise:
    revision++===0?{...snapshot(),revision:"rev1"}:next.promise);
  await ui.type("旧草稿");await ui.click("纠偏");
  next.resolve(snapshot([lane],"other"));await tick();
  action.reject(new Error("旧任务失败"));await tick();
  assert.equal(ui.input().value,"");
  assert.doesNotMatch(ui.box.textContent,/旧任务失败/);
});

test("wrong, missing and negative acknowledgements keep control drafts and report failure",async t=>{
  const rejected=[null,{ok:false,jobId:"job",target:"child"},{ok:true,jobId:"job",target:"another"},{ok:true,jobId:"job",stoppedTarget:"another"}];
  const ui=await render(t,a=>a.action==="list"?snapshot():rejected.shift());
  await ui.type("检验");
  for(const button of ["纠偏","纠偏","纠偏","停止此路"]){
    await ui.click(button);
    assert.match(ui.find("role","alert").textContent,/未确认/);
    assert.equal(ui.input().value,"检验");
  }
  assert.equal(rejected.length,0);
});

test("connection loss discards stale revision for a full retry and breaks on hidden pages",async t=>{
  const doc=new EventTarget();
  globalThis.document=doc;t.after(()=>delete globalThis.document);
  const hold=pending();
  const ui=await render(t,a=>a.afterRevision?hold.promise:{...snapshot(),revision:"v"});
  assert.equal(ui.calls[1].args.afterRevision,"v");
  hold.reject(new Error("失去连接"));await tick();
  assert.match(ui.box.textContent,/失去连接/);
  doc.visibilityState="hidden";await ui.click("重试");
  assert.equal(ui.calls.length,2);
  doc.visibilityState="visible";doc.dispatchEvent(new Event("visibilitychange"));
  assert.deepEqual(ui.calls[2].args,{chat:"c",action:"list"});
  ui.root.unmount();
  assert.equal(ui.calls[2].signal.aborted,true);
});

test("transcript buttons replace pending reads and reject a response for a different child",async t=>{
  const holds=[pending(),pending()];
  const ui=await render(t,a=>a.action==="list"?snapshot([lane,{...lane,childId:"next",role:"统计"}]):holds[a.childId==="next"?1:0].promise,{},Card);
  ui.find("aria-label","查看泳道轨迹 审稿人").fire("click");
  ui.find("aria-label","查看泳道轨迹 统计").fire("click");
  assert.equal(ui.calls[1].signal.aborted,true);
  holds[1].resolve({childId:"child",messages:[{content:"错误对象"}]});
  holds[0].resolve({childId:"child",messages:[{content:"已失效"}]});
  await tick();
  assert.match(ui.find("role","alert").textContent,/子任务不符/);
  assert.doesNotMatch(ui.box.textContent,/已失效|错误对象/);
});

test("one stored revision replays on a second mount, and an idle cursor does not spin",async t=>{
  const win=new EventTarget();
  globalThis.window=win;t.after(()=>delete globalThis.window);
  const ui=await render(t,a=>a.afterRevision?{revision:"1",unchanged:true}:{...snapshot([]),revision:"1"});
  assert.equal(ui.calls.length,1);
  win.dispatchEvent(new Event("sciauto-context-updated"));await tick();
  assert.equal(ui.calls.length,2);
  assert.equal(ui.calls[1].args.afterRevision,"1");
  let latest;
  const request=async()=>snapshot();
  const leave=subscribeLanes(request,"p","c",()=>{});
  await tick();
  const last=subscribeLanes(request,"p","c",v=>{latest=v;});
  assert.equal(latest.data.swimlanes.lanes[0].childId,"child");
  leave();last();
  ui.root.unmount();
});

test("read-only inspector exposes real reviewer progress, not writable steer controls",async t=>{
  const detail={...lane,admissionLabel:"独立复核",reviewRounds:[{stage:"spec",text:"规格已核对"},{stage:"quality",text:"质量已核对"}]};
  const ui=await render(t,()=>snapshot([detail]),{writable:false},Card);
  assert.match(ui.find("data-rail-lane","child").textContent,/独立复核.*规格已核对.*质量已核对/);
  assert.equal(ui.input(),undefined);
  await ui.show({writable:true});
  assert.ok(ui.find("aria-label","泳道纠偏 审稿人"));
  await ui.show({writable:false});
  assert.equal(ui.input(),undefined);
});
