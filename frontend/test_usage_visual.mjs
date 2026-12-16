import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
const [{CapabilitiesAndSettingsWorkspace:Settings}]=await loadShell("workspaces/settings-workspace.js");

async function diagnostics(t,rows){
  const {root,find}=mount(t);
  root.render(h(Settings,{initialSection:"runtime",project:{id:"p"},session:{id:"c"},
    request:async(_,packet)=>packet?.args?.action==="context-timeline"?
    {cacheHitPct:42.86,timeline:[{round:1,model:"foreign"}],chatTimeline:rows,
      family:{parent:"c",familyTotalTokens:1780,parentTokens:1480,children:[{totalTokens:300}],estimatedTokens:300,
        hasUsage:rows.length>0,incompleteUsageRounds:2}}:{items:[]}}));
  await tick(); await tick();
  return find("data-context-timeline","true");
}
test("a new session never borrows global usage, models or cache ratios",async t=>{
  const panel=await diagnostics(t,[]);
  assert.doesNotMatch(panel.textContent,/foreign|43%|会话合计|子任务/);
  assert.match(panel.textContent,/暂无本会话/);
});
test("a reported zero cache is a valid observation and produces a zero percentage",async t=>{
  const panel=await diagnostics(t,[{round:1,inputTokens:40,cacheReadTokens:0,outputTokens:0}]);
  assert.match(panel.textContent,/0%/);
  assert.match(panel.textContent,/实报 1\s*\/\s*1 轮/);
  assert.equal(panel.all().filter(n=>n.attrs?.["data-token-point"]==="cache").length,1);
});
test("cache is part of input, uncovered rounds and estimated readings stay distinct",async t=>{
  const panel=await diagnostics(t,[
    {round:1,model:"real",inputTokens:1200,outputTokens:280,cacheReadTokens:900},
    {round:2,model:"partial",inputTokens:null,outputTokens:0,cacheReadTokens:null},
    {round:3,model:"estimate",inputTokens:230,outputTokens:70,usageEstimated:true}]);
  assert.match(panel.textContent,/75%/);
  assert.match(panel.textContent,/实报 1\s*\/\s*3 轮/);
  assert.match(panel.textContent,/in — · cache — · out 0/);
  assert.match(panel.textContent,/子任务 300/);
  assert.match(panel.textContent,/含估算 300/);
  assert.match(panel.textContent,/2 轮不完整/);
  assert.equal(panel.all().filter(n=>n.attrs?.["data-token-point"]==="cache").length,1);
  assert.equal(panel.all().filter(n=>n.attrs?.["data-token-point"]==="total").length,1);
});
