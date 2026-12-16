import assert from "node:assert/strict";
import test from "node:test";
import {h, loadShell, mount, tick} from "./tests/shell_dom.mjs";

const [{GatewayAndQuotaSettingsPanel: Panel, GatewayComposerSummaryBar: Summary}] =
  await loadShell("../ui/model-picker.js");
const today = {requests:2, costUsd:0, unknownCostRequests:2, reservedUsd:0.5};
const month = {requests:5, costUsd:1.2, unknownCostRequests:2, estimatedCostRequests:1, reservedUsd:0.5};
const usage = {
  todayRequests:2, todayCostUsd:0, todayUnknownCostRequests:2, todayReservedUsd:0.5,
  monthRequests:5, monthCostUsd:1.2, monthUnknownCostRequests:2, monthEstimatedCostRequests:1, monthReservedUsd:0.5,
};
const gateway = {today, month, providers:[{id:"a", ...usage}, {id:"pending", todayReservedUsd:2}],
  topModels:[{providerId:"a", model:"m", ...usage}]};

async function panel(t, providers=[]) {
  const {box, root, find} = mount(t);
  const writes = [];
  const request = async (_, {op, args}) => {
    if (op==="status") return {gateway, customProviders:providers};
    if (op==="save") writes.push(args);
    return {};
  };
  root.render(h(Panel, {request}));
  await tick();
  const input = key => find("data-provider-input",key);
  const click = async (key,value) => {find("data-"+key,value).fire("click"); await tick();};
  const type = async (key,value) => {input(key).fire("input",{target:{value}}); await tick();};
  return {box, find, writes, input, type, edit:id=>click("edit-provider",id), save:()=>click("provider-action","save")};
}

function assertBreakdown(text) {
  assert.doesNotMatch(text, /\$0\.00\b/);
  assert.match(text, /费用未知/);
  assert.match(text, /小计 \$1\.20/);
  assert.match(text, /2 次费用未知/);
  assert.match(text, /1 次估算/);
  assert.match(text, /在途预留 \$0\.50/);
  assert.doesNotMatch(text, /\$1\.70/);
}

test("gateway, provider and model rows distinguish partial prices, unpriced calls and pending holds", async t => {
  const {find} = await panel(t);
  const kpi = p => find("data-ccswitch-kpi",p).textContent;
  assertBreakdown(kpi("today")+" "+kpi("month"));
  assertBreakdown(find("data-ccswitch-provider-row","a").textContent);
  assertBreakdown(find("data-ccswitch-model-usage","m").textContent);
  assert.match(find("data-ccswitch-provider-row","pending").textContent, /在途预留 \$2\.00/);
});

test("composer does not show unknown or absent costs as free, and preserves tiny reservations", t => {
  const {root,find} = mount(t);
  const display = data => {
    root.render(h(Summary,{gateway:data}));
    return find("data-ccswitch-spend-pill","true");
  };
  const pill = display(gateway);
  assert.match(pill.textContent,/费用未知/);
  assertBreakdown(pill.attrs["data-sciauto-tip"]);
  const missing = display({today:{requests:7,costUsd:null}});
  assert.match(missing.textContent,/费用未知/);
  assert.doesNotMatch(missing.textContent,/\$0\.00|本月/);
  const low = display({today:{requests:2,costUsd:0,reservedUsd:0.000001}});
  assert.match(low.textContent,/今日 \$0\.00/);
  assert.match(low.attrs["data-sciauto-tip"],/在途预留 <\$0\.0001/);
});

const direct = {id:"saved",protocol:"openai_compatible",baseUrl:"https://host.invalid/v1",
  models:[{slug:"m",label:"M"}],name:"Lab",inputPricePerM:0.27,outputPricePerM:1.1};

test("editing unrelated fields keeps old prices, including legacy records with one rate", async t => {
  const ui = await panel(t,[direct,{...direct,id:"legacy",outputPricePerM:null}]);
  await ui.edit("saved");
  assert.equal(ui.input("inputPricePerM").value,"0.27");
  assert.equal(ui.input("outputPricePerM").value,"1.1");
  await ui.edit("legacy");
  assert.equal(ui.input("outputPricePerM").value,"");
  await ui.save();
  assert.equal(ui.writes[0].id,"legacy");
  assert.ok(!("inputPricePerM" in ui.writes[0]) && !("outputPricePerM" in ui.writes[0]));
});

test("saving a changed rate pair requires valid USD prices and permits explicit removal", async t => {
  const ui = await panel(t,[direct]);
  await ui.edit("saved");
  assert.match(ui.box.textContent,/在途预留/);
  assert.match(ui.box.textContent,/账单/);
  for (const value of ["","0","-1","NaN","0.00001"]) {
    await ui.type("inputPricePerM",value);
    await ui.save();
    assert.equal(ui.writes.length,0);
    assert.match(ui.box.textContent,/单价.*正数/);
  }
  await ui.type("inputPricePerM","0.05");
  await ui.type("outputPricePerM","2.45");
  await ui.save();
  assert.equal(ui.writes[0].inputPricePerM,0.05);
  assert.equal(ui.writes[0].outputPricePerM,2.45);
  await ui.type("inputPricePerM","");
  await ui.type("outputPricePerM","");
  await ui.save();
  assert.equal(ui.writes[1].inputPricePerM,null);
  assert.equal(ui.writes[1].outputPricePerM,null);
});

test("invalid limits cannot silently disable a budget, and an explicit zero multiplier survives", async t => {
  const ui = await panel(t,[{...direct,limitDailyUsd:0.01,limitMonthlyUsd:22}]);
  await ui.edit("saved");
  for (const key of ["limitDailyUsd","limitMonthlyUsd","costMultiplier"]) {
    for (const value of ["-1","0.00001","NaN","1e9","1.23456"]) {
      await ui.type(key,value);
      await ui.save();
      assert.equal(ui.writes.length,0);
      assert.match(ui.box.textContent,/预算|倍率/);
    }
    await ui.type(key,"0");
    await ui.save();
    assert.equal(ui.writes.length,key==="costMultiplier" ? 1 : 0);
    await ui.type(key,key==="limitDailyUsd" ? "0.0001" : "");
  }
  assert.equal(ui.writes[0].costMultiplier,0);
  assert.equal(ui.writes[0].limitDailyUsd,0.0001);
  assert.equal(ui.writes[0].limitMonthlyUsd,null);
});

test("unreported, negative and partial costs stay distinct from measured zero", t => {
  const {root,find}=mount(t);
  const spend = today => {
    root.render(h(Summary,{gateway:{today}}));
    return find("data-ccswitch-spend-pill","true").textContent;
  };
  for (const costUsd of [null,undefined,"","NaN",-5,false]) assert.match(spend({costUsd}),/费用未知/);
  assert.match(spend({costUsd:0,requests:3,unknownCostRequests:1}),/小计 \$0\.00/);
  assert.match(spend({costUsd:0.005,requests:1,estimatedCostRequests:1}),/\$0\.0050.*估算/);
});
