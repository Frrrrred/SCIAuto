import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount } from "./tests/shell_dom.mjs";

const [{ ConversationWorkspace }] = await loadShell("workspaces/conversation-workspace.js");

const reported = { status:"succeeded", inputTokens:80, outputTokens:20, cacheReadInputTokens:10,
  estimated:false, costUsd:0.00001, revision:0 };
function member(model, performance) {
  return { model, label:"审校助手", role:model, performance, historyCount:18, feedbackCount:3 };
}
function goal(id,...members) {
  return { id, status:"complete", objective:"核对实验", adaptive:{learn:true},
    team:{ members, opinions:members.filter(m=>m.performance?.status==="succeeded")
      .map(({role,model,label})=>({role,model,label,summary:"意见"+model})) } };
}
function desk(t) {
  const { root, find }=mount(t);
  function show(goals,chat="chat") {
    root.render(h(ConversationWorkspace,{activeProject:{id:"proj"},
      session:{project:"proj",id:chat,messages:[]},goals,request:()=>assert.fail("comparison must remain local")}));
    return find("data-model-comparison","true");
  }
  return { show, row:id=>find("data-model-row",id), find };
}

test("one conversation comparison groups by model id, keeps sample sizes honest and preserves feedback",t=>{
  const {show,row,find}=desk(t);
  const goals=[
    goal("first",member("a",reported),member("b",{...reported,inputTokens:160,outputTokens:40,costUsd:0})),
    goal("later",member("a",{status:"failed"}),member("b",{status:"cancelled"})),
    goal("last",member("a",{status:"unknown"}),member("c",null)),
  ];
  const before=structuredClone(goals);
  const chart=show(goals);
  assert.ok(chart,"session comparison");
  assert.equal(chart.tagName,"DETAILS");
  assert.match(chart.firstChild.textContent,/本会话.*2 个模型.*5 条.*2\/3.*2\/5/);
  assert.equal(row("c"),undefined);
  assert.match(row("a").textContent,/审校助手.*a.*3 条.*50%.*1\/2.*未确认 1/);
  assert.match(row("b").textContent,/审校助手.*b.*2 条.*100%.*1\/1.*已取消 1/);
  assert.match(row("a").textContent,/100 Token.*1\/3.*输入 80.*输出 20/);
  assert.match(row("a").textContent,/\$0\.00001.*2 条未知/);
  assert.match(row("b").textContent,/\$0.*1 条未知/);
  assert.doesNotMatch(chart.textContent,/18 条|360 Token|意见a/);
  const bars=row("a").all().filter(el=>el.attrs["data-model-bar"]);
  assert.deepEqual(bars.map(el=>el.attrs["data-model-bar"]),["success","tokens"]);
  assert.match(bars[0].firstChild.attrs.style,/width:\s*50%/);
  assert.match(bars[1].firstChild.attrs.style,/width:\s*40%/);
  assert.match(bars[1].childNodes[1].attrs.style,/width:\s*10%/);
  assert.ok(find("data-team-feedback","5"));
  assert.deepEqual(goals,before);
});

test("estimated, missing or partial usage never becomes a measured zero, while a real zero remains visible",t=>{
  const {show,row}=desk(t);
  const a=member("a",{...reported,estimated:true,costUsd:null});
  const b=member("b",{status:"unknown",estimated:false,inputTokens:0,outputTokens:null});
  const c=member("c",{status:"failed",estimated:false,inputTokens:0,outputTokens:0,costUsd:0});
  const chart=show([goal("mix",a,b,c)]);
  assert.ok(chart);
  assert.match(row("a").textContent,/用量未知.*0\/1.*估算 1.*成本未知/);
  assert.doesNotMatch(row("a").textContent,/100 Token|\$/);
  assert.match(row("b").textContent,/交付率未知.*未确认 1.*用量未知.*0\/1.*成本未知/);
  assert.doesNotMatch(row("b").textContent,/%|0 Token|\$/);
  assert.match(row("c").textContent,/0%.*0\/1.*0 Token.*1\/1.*\$0/);
  assert.doesNotMatch(row("c").textContent,/条未知/);
  assert.doesNotMatch(chart.textContent,/NaN|Infinity/);
});

test("unconfirmed outcomes, invalid amounts and missing source flags do not imply successful or free work",t=>{
  const {show,row}=desk(t);
  const chart=show([goal("pending",
    member("a",{...reported,status:"cancelled",costUsd:-1}),
    member("b",{...reported,status:"unknown",costUsd:null}),
    member("c",{...reported,status:"unknown",estimated:null,costUsd:null}),
    member("d",{...reported,status:"unknown",inputTokens:-10,costUsd:null}))]);
  assert.match(chart.firstChild.textContent,/交付率未知.*实报 2\/4/);
  assert.doesNotMatch(chart.textContent,/\$|NaN|Infinity|0\/0|0%/);
  assert.match(row("a").textContent,/100 Token.*成本未知/);
  assert.match(row("c").textContent,/实报用量未知/);
  assert.match(row("d").textContent,/实报用量未知/);
});

test("empty plans and a single record stay in the original member view, switching chats drops stale totals",t=>{
  const {show,row}=desk(t);
  assert.equal(show([goal("planned",member("one",null),member("two",null))]),undefined);
  const first=goal("a",member("one",reported));
  assert.equal(show([first]),undefined);
  assert.ok(show([first,goal("b",member("one",reported))]));
  assert.match(row("one").textContent,/2 条.*2\/2.*200 Token.*\$0\.00002/);
  assert.equal(show([],"other"),undefined);
  assert.equal(row("one"),undefined);
});

test("delivery, ratings and costs stay separate even for charged failures and cancelled attempts",t=>{
  const {show,row}=desk(t);
  const goals=[
    goal("reviewed",member("m",{...reported,feedback:4})),
    goal("delivered",member("m",reported)),
    goal("failed",member("m",{...reported,status:"failed",feedback:5})),
    goal("aborted",member("m",{...reported,status:"cancelled",feedback:5})),
    goal("empty",member("other",{...reported,feedback:"5"})),
    {...goal("disabled",member("off",{...reported,feedback:5})),adaptive:{learn:false}},
  ];
  const chart=show(goals);
  assert.match(row("m").textContent,/用户评分 4\.0\/5.*1\/2/);
  assert.match(row("m").textContent,/400 Token.*\$0\.00004/);
  assert.match(row("other").textContent,/未评价.*样本少/);
  assert.match(row("off").textContent,/未评价/);
  assert.match(chart.textContent,/交付率/);
  assert.match(chart.textContent,/科研结论.*人工核验/);
  assert.doesNotMatch(chart.textContent,/成功率|已验证/);
});
