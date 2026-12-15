import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ MissionAndAutomationsHub }] = await loadShell("../ui/mission-and-automations.js");
const click = async node => { assert.ok(node,"找不到对应操作"); node.fire("click"); await tick(); };
const rule = {id:"a",projectId:"p",title:"核对文献",enabled:true};
const receipt = (id,automationId="a",projectId="p") =>
  ({id, automationId,projectId,title:"核对文献",artifactPath:id+".md",status:"ok"});

async function dashboard(t,runs=[],reply,action) {
  const v=mount(t),calls=[];
  const request=async (name,{op,args,project})=>{
    calls.push({op,args,project});
    if (action && (op==="create" || op==="run-now" || op==="update")) return action(op);
    if (op==="read-receipt") return reply ? reply(args) :
      {ok:true,run:runs.find(r=>r.id===args.runId),markdown:"本次巡检报告"};
    return {ok:true,summary:{},missions:[{id:"m",status:"running"}],inbox:[],
      templates:[{id:"check",title:"检查"}],items:[rule],recentRuns:runs};
  };
  v.root.render(h(MissionAndAutomationsHub,{project:{id:"p"},request,subscribeEvents:()=>()=>{}}));
  await tick();
  return {...v,calls,button:text=>v.box.all().find(el=>el.tagName==="BUTTON" && el.textContent===text)};
}

test("one accessible row covers overview, inbox, running, all tasks and rules",async t=>{
  const v=await dashboard(t);
  const tabs=()=>v.box.all().filter(n=>n.attrs.role==="tab");
  assert.equal(tabs().length,5);
  assert.ok(!v.find("aria-label","按状态查看任务"));
  await click(tabs()[4]);
  tabs()[4].fire("keydown",{key:"End",currentTarget:tabs()[4]});
  await tick();
  assert.equal(tabs()[4].attrs["aria-selected"],"true");
  await click(v.button("运行中1"));
  assert.equal(v.button("运行中1").attrs["aria-selected"],"true");
  await click(tabs()[0]);
  assert.ok(v.find("data-automations-panel","true"));
  assert.ok(v.find("data-attention-inbox","true"));
  assert.equal(v.calls.length,3);
});

async function monitor(t,reply) {
  const ui=mount(t),calls=[];
  let job="first";
  async function request(name,payload) {
    const op=payload.op || name;
    calls.push({op,...payload});
    const fallback={ok:true,summary:{},inbox:[],items:[],templates:[],
      missions:[{id:"task",projectId:"p",chatId:"c",status:"running",stopId:job}]};
    const result=await reply(op);
    return result===undefined ? fallback : result;
  }
  ui.root.render(h(MissionAndAutomationsHub,{project:{id:"p"},request,subscribeEvents:()=>()=>{}}));
  await tick();
  return {...ui,calls,changeJob:id=>{job=id;},
    button:text=>ui.box.all().find(el=>el.tagName==="BUTTON" && el.textContent===text)};
}

test("mission refresh has one retry action, coalesces same-frame clicks and preserves rule drafts",async t=>{
  const response=Promise.withResolvers();
  let mode="ready";
  const ui=await monitor(t,async op=>{
    if(op==="snapshot" && mode==="failed")throw Error("读取中断");
    if(op==="snapshot" && mode==="retry")await response.promise;
  });
  const title=()=>ui.find("aria-label","自动化规则标题");
  title().fire("input",{target:{value:"尚未保存的巡检"}});await tick();
  mode="failed";
  await click(ui.button("刷新"));
  assert.match(ui.find("role","alert").textContent,/读取中断/);
  assert.ok(!ui.button("刷新"));
  mode="retry";
  const retry=ui.button("重试");
  retry.fire("click");retry.fire("click");await tick();
  assert.ok(ui.button("刷新中…").disabled);
  assert.equal(ui.calls.length,9);
  response.resolve();await tick();
  assert.equal(title().value,"尚未保存的巡检");
  assert.ok(!ui.button("刷新").disabled);
  assert.ok(!ui.find("role","alert"));
});

test("stop requires explicit acknowledgement and follows a job rather than its chat",async t=>{
  let requested=false;
  const ui=await monitor(t,op=>op==="stop-turn"?{requested}:undefined);
  const stops=()=>ui.calls.filter(c=>c.op==="stop-turn");
  await click(ui.button("停止运行"));
  assert.match(ui.find("role","alert").textContent,/未收到停止确认/);
  requested=true;
  const stop=ui.button("停止运行");
  stop.fire("click");stop.fire("click");await tick();
  assert.equal(stops().length,2);
  assert.ok(!ui.find("role","alert"));
  assert.ok(ui.button("已请求停止").disabled);
  await click(ui.button("已请求停止"));
  await click(ui.button("刷新"));
  assert.equal(stops().length,2);
  assert.ok(ui.button("已请求停止").disabled);
  ui.changeJob("next");
  await click(ui.button("刷新"));
  assert.ok(!ui.button("停止运行").disabled);
  await click(ui.button("停止运行"));
  assert.deepEqual(stops().map(c=>[c.project,c.chat,c.job]),[["p","c","first"],["p","c","first"],["p","c","next"]]);
});

test("an empty stop response never implies cancellation",async t=>{
  const ui=await monitor(t,op=>op==="stop-turn"?null:undefined);
  await click(ui.button("停止运行"));
  assert.match(ui.find("role","alert").textContent,/未收到停止确认/);
  assert.ok(ui.button("停止运行"));
});

test("a late receipt cannot cover the inbox after leaving the report list",async t=>{
  const pending=Promise.withResolvers(),run=receipt("requested");
  const v=await dashboard(t,[run],()=>pending.promise);
  await click(v.find("data-automation-latest","a"));
  await click(v.button("待办事项0"));
  pending.resolve({ok:true,run,markdown:"其他页面的报告"});
  await tick();
  assert.ok(!v.find("data-automation-receipt-drawer","true"));
  assert.ok(v.find("data-attention-inbox","true"));
});

test("same-frame rule submissions cannot create or run twice, failed drafts stay editable",async t=>{
  const pending=Promise.withResolvers();
  const v=await dashboard(t,[],null,()=>pending.promise);
  const title=v.find("aria-label","自动化规则标题");
  title.value="待核对";
  title.fire("input");
  await tick();
  const form=v.box.all().find(n=>n.tagName==="FORM");
  form.fire("submit");
  form.fire("submit");
  v.find("data-automation-run-now","a").fire("click");
  await tick();
  assert.deepEqual(v.calls.slice(3).map(c=>c.op),["create"]);
  assert.ok(title.disabled);
  pending.reject(Error("模拟保存中断"));
  await tick();
  assert.equal(title.value,"待核对");
  assert.ok(!title.disabled);
  assert.match(v.box.textContent,/模拟保存中断/);
});

test("a rule opens its latest matching report beyond the first six rows without running it", async t=>{
  const runs=[receipt("wrong-project","a","q"),...Array.from({length:6},(_,i)=>receipt("other-"+i,"b")),
    receipt("latest"),receipt("previous")];
  const v=await dashboard(t,runs);
  const opener=v.find("data-automation-latest","a");
  const focus=[];
  assert.ok(opener);
  opener.focus=()=>focus.push("returned");
  await click(opener);
  assert.deepEqual(v.calls.slice(3),[{project:"p",op:"read-receipt",args:{runId:"latest",artifactPath:"latest.md"}}]);
  assert.ok(v.find("data-automation-receipt-drawer","true"));
  await click(v.button("收起报告"));
  assert.deepEqual(focus,["returned"]);
  assert.ok(!v.find("data-automation-receipt-drawer","true"));
  assert.ok(!v.find("data-automation-view-receipt","previous"));
  await click(v.find("data-expand-receipts","true"));
  assert.ok(v.find("data-automation-view-receipt","previous"));
  assert.equal(v.calls.length,4);
});

test("citation patrol labels only checked fields and distinguishes old receipts",async t=>{
  const metrics={citationTiers:{external_verified:["demo"]}};
  const v=await dashboard(t,[{...receipt("latest"),metrics}]);
  const drawer=()=>v.find("data-automation-receipt-drawer","true").textContent;
  await click(v.find("data-automation-latest","a"));
  assert.match(drawer(),/旧版.*重新巡检/);
  await click(v.button("收起报告"));
  metrics.citationAuditVersion=3;
  await click(v.find("data-automation-latest","a"));
  assert.match(drawer(),/已核对题名与年份：1/);
  assert.doesNotMatch(drawer(),/外部权威已核实|旧版/);
});

test("a missing or unrelated report cannot open from the current rule",async t=>{
  const v=await dashboard(t,[receipt("foreign","a","q"),receipt("other","b")]);
  assert.ok(!v.find("data-automation-latest","a"));
});

test("editing a rule replaces the create form, canceling brings back the draft",async t=>{
  const v=await dashboard(t);
  const field=()=>v.find("aria-label","自动化规则标题");
  field().value="我的草稿";field().fire("input");await tick();
  await click(v.find("data-automation-edit","a"));
  assert.ok(!field());
  assert.equal(v.find("aria-label","编辑规则标题").value,"核对文献");
  await click(v.button("取消"));
  assert.equal(field().value,"我的草稿");
  assert.equal(v.calls.length,3);
});
