import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
import { checkedIntegrity as passed } from "./tests/integrity_fixture.mjs";

const [{ManuscriptAndLiteratureWorkspace: Workspace, releaseMetrics}] =
  await loadShell("workspaces/manuscript-workspace.js");
const coverage = passed.inputCoverage;
const broken = {...passed, passed:false, assessment:"unchecked",
  inputCoverage:{...coverage,analysisCode:false},
  inputStatus:{...passed.inputStatus,analysisCode:{state:"syntax_error",parser:"failed",line:9}},
  checks:{...passed.checks,silent_nan_or_inf_drop:"unchecked"},
};

test("full input coverage is not a pass when findings, parse failures or legacy receipts exist",()=>{
  const metric = integ=>releaseMetrics({integ})[1];
  assert.equal(metric(passed).tone,"emerald");
  assert.match(metric(passed).meta,/通过/);
  for (const row of [
    {passed:true,inputCoverage:coverage},
    {...passed,findingCount:1,findings:[{mode:"trial_log_invalid"}]},
    {...passed,checks:{...passed.checks,train_test_split_leakage:"unchecked"}},
    {...passed,checks:{...passed.checks,silent_nan_or_inf_drop:"not_applicable"}},
    {...passed,checks:{...passed.checks,baseline_hyperparam_asymmetry:"not_applicable"}},
    {...passed,checks:{...passed.checks,future_rule:"failed"}},
    {...passed,checks:{...passed.checks,future_rule:"unchecked"}},
    {...passed,findingCount:0,findings:[{mode:"trial_log_invalid"}]},
    {...passed,inputStatus:{...passed.inputStatus,analysisCode:{state:"valid",parser:"failed"}}},
    {...passed,inputCoverage:{...coverage,other:false}},
    {...passed,inputStatus:broken.inputStatus},
  ]) {
    assert.equal(metric(row).score,"other" in row.inputCoverage ? 80 : 100);
    assert.doesNotMatch(metric(row).meta,/通过/);
    assert.equal(metric(row).tone,"amber");
  }
  assert.equal(metric(broken).score,75);
  assert.match(metric(broken).meta,/语法/);
  assert.match(metric(broken).meta,/3\/4/);
});

test("gate details expose the failed line and rule state, stale receipts cannot enable release",async t=>{
  const {box,root,find} = mount(t);
  const passes = [];
  let integrity = broken;
  const request = async op=>op==="lab-resources"?{passed:true,prose:{passed:true},integrity}:{items:[]};
  root.render(h(Workspace,{project:{id:"p"},session:{id:"s"},request,writable:true,
    onManuscriptGatePass:value=>passes.push(value)}));
  await tick();
  async function check(value) {
    integrity=value;
    box.all().find(e=>e.tagName==="BUTTON"&&e.textContent==="开始检查").fire("click");
    await tick();
    return passes.at(-1);
  }
  assert.equal(await check(broken),false);
  const details = find("aria-label","统计核验明细");
  assert.match(details.textContent,/第 9 行/);
  assert.match(details.textContent,/未核查/);
  assert.equal(await check({passed:true,inputCoverage:coverage}),false);
  assert.equal(await check(passed),true);
});
