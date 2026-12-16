import {test} from "node:test";
import assert from "node:assert/strict";
import {h, loadShell, mount, tick} from "./tests/shell_dom.mjs";

const [{SubagentSwimlanesPanel:Panel},{LiveAgentsCard:Card}] =
  await loadShell("subagents-open.js","../ui/context-rail-ext.js");

function lane(childId,status,fields={}) {
  return {childId,role:"核查"+childId,status,...fields};
}

async function view(t,lanes,{desktop=false,writable=false,matrix}={}) {
  const ui=mount(t),calls=[];
  let rows=lanes;
  const request=async (op,{args})=>{
    calls.push([op,args.action]);
    return {swimlanes:{jobId:"job",lanes:rows},matrix};
  };
  const props=desktop?{project:{id:"p"},session:{id:"c"}}:{project:"p",chat:"c"};
  ui.root.render(h(desktop?Card:Panel,{...props,writable,request}));
  await tick();
  return {...ui,calls,update:async next=>{
    rows=next;
    globalThis.window.dispatchEvent(new Event("sciauto-context-updated"));
    await tick();
  }};
}

test("desktop collaboration card renders the actual concurrent branches and authorized controls",async t=>{
  const rows=[
    lane("a","running",{model:"ccs-via-official--alpha",roundsUsed:2,maxRounds:5,
      toolTrace:[{name:"read"},{name:"write",rejected:true}]}),
    lane("b","running",{model:"local--beta",liveText:"独立核对中"}),
    lane("c","queued"),lane("d","completed",{summary:"读取成功"}),lane("e","failed"),
  ];
  const ui=await view(t,rows,{desktop:true});
  const flow=ui.find("data-team-stage","concurrent");
  assert.match(flow.textContent,/分派 5 路.*并发执行.*完成 1 \/ 5/);
  assert.equal(flow.all().find(el=>el.attrs.role==="img").attrs["aria-label"],
    "等待中 1 路，运行中 2 路，已完成 1 路，运行失败 1 路");
  assert.match(ui.find("data-team-segment","running").attrs.style,/flex-grow:2/);
  assert.match(ui.find("data-team-segment","failed").attrs.style,/flex-grow:1/);
  assert.equal(ui.find("data-team-segment","stopped"),undefined);
  const first=ui.find("data-rail-lane","a");
  assert.match(first.textContent,/核查a.*运行中.*ccs-via-official--alpha.*第 2 轮.*上限 5.*工具 2 次.*拒绝 1 次/);
  assert.match(ui.find("data-rail-lane","b").textContent,/local--beta.*独立核对中/);
  assert.ok(ui.find("aria-label","查看泳道轨迹 核查b"));
  assert.equal(ui.find("aria-label","泳道纠偏 核查b"),undefined);
  assert.deepEqual(ui.calls,[["lab-resources","list"]]);
});

test("finished and interrupted branches keep separate outcomes, checks and source disclosures",async t=>{
  const item={roles:["甲","乙"],statement:"样本量",sources:[{role:"甲",childId:"a",original:"原始依据"}]};
  const ui=await view(t,[
    lane("a","completed",{model:"alpha",durationMs:1250,requirementChecks:[{verified:true},{verified:false}],
      reviewRounds:[{stage:"spec",text:"规格意见"},{stage:"quality",text:"质量意见"}]}),
    lane("b","interrupted",{liveText:"部分文字"}),lane("c","stopped"),lane("d","failed")
  ],{matrix:{agreements:[item],disagreements:[item],uniqueFindings:[]}});
  assert.equal(ui.find("data-lanes-state","history").tagName,"DETAILS");
  const flow=ui.find("data-team-stage","finished");
  assert.match(flow.textContent,/完成 1 \/ 4/);
  for(const state of ["interrupted","stopped","failed","completed"])assert.ok(ui.find("data-team-segment",state));
  assert.match(ui.find("data-lane","a").textContent,/已核验 1 \/ 2 项.*规格意见.*质量意见/);
  assert.match(ui.find("data-lane","b").textContent,/已中断.*未完成的输出.*部分文字/);
  assert.match(ui.find("aria-label","意见分类统计").textContent,/共识 1.*分歧 1/);
  assert.match(ui.find("data-source-child","a").textContent,/原始依据/);
  assert.doesNotMatch(flow.textContent,/全部成功|已采纳/);
});

test("revisions preserve drafts while a queue becomes active then closes",async t=>{
  globalThis.window=new EventTarget();
  t.after(()=>delete globalThis.window);
  const ui=await view(t,[lane("a","queued")],{writable:true});
  assert.ok(ui.find("data-team-stage","waiting"));
  const input=ui.find("aria-label","核查a 纠偏指令");
  input.value="保留草稿"; input.fire("input"); await tick();
  await ui.update([lane("a","running",{model:"test-model",roundsUsed:1})]);
  assert.ok(ui.find("data-team-stage","running"));
  assert.equal(ui.find("aria-label","核查a 纠偏指令").value,"保留草稿");
  await ui.update([lane("a","completed",{summary:"已完成核验"})]);
  assert.ok(ui.find("data-team-stage","finished"));
  assert.equal(ui.find("aria-label","核查a 纠偏指令"),undefined);
  assert.equal(ui.calls.length,3);
});

test("unrecorded models, rounds and status are never filled from another branch",async t=>{
  const ui=await view(t,[lane("a","future"),lane("b","completed",{model:"model-b",roundsUsed:3})]);
  assert.ok(ui.find("data-team-stage","unknown"));
  const missing=ui.find("data-lane","a");
  assert.match(missing.textContent,/状态未记录.*模型未记录/);
  assert.doesNotMatch(missing.textContent,/model-b|第 .*轮|工具 .*次|已核验|NaN|undefined/);
  assert.equal(ui.find("aria-label","意见分类统计"),undefined);
  const idle=await view(t,[]);
  assert.equal(idle.find("aria-label","子任务分流与执行状态"),undefined);
});

test("older snapshots without structured tool or review records do not invent evidence",async t=>{
  const ui=await view(t,[lane("a","completed",{roundsUsed:0,maxRounds:4,durationMs:-1,
    toolTrace:"legacy",requirementChecks:"unavailable",reviewRounds:{},summary:"已录入的答复"})]);
  const row=ui.find("data-lane","a");
  assert.match(row.textContent,/已录入的答复/);
  assert.doesNotMatch(row.textContent,/工具 .*次|已核验|第 .*轮|毫秒| ms|未完成的输出/);
});
