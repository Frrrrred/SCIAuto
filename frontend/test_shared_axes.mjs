import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{InlineWorkflowsPanel}] = await loadShell("../ui/dag-workflow.js");
const id="1".repeat(32),revision="a".repeat(64);
const panel={points:[[78,210],[319,129],[560,48]],lines:[[[78,210],[560,48]]]};
const axes={x:{label:"x (s)",ticks:["1","3"]},y:{label:"y (m)",ticks:["3","9"]},
  before:panel,after:{...panel,points:[[78,210],[319,150],[560,48]]}};
const chart={id,method:"ols",path:"result.csv",edited:false,status:"changed",stats:[],
  oldSvg:btoa("<svg/>"),newSvg:btoa("<svg />"),sharedAxes:axes};

async function show(t,figure=chart,deferredFigures=[],page) {
  const ui=mount(t),calls=[];
  const scope={workflowId:"test",workflowRevision:revision};
  const request=async(op,{args})=>{
    calls.push(args.action);
    if(args.action==="workflows-list")return {workflows:[{id:"test",status:"complete",workflowRevision:revision}]};
    if(args.action==="workflow-topology")return {...scope,status:"complete",edges:[],nodes:[],lastRecompute:{id}};
    assert.equal(args.action,"workflow-recompute-result");
    if ("figureOffset" in args) return page(args,scope);
    return {result:{...scope,id,nodes:["fit"],kept:[],outputs:[],archiveSha256:revision,
      comparison:{tables:[],figures:[figure],deferredFigures}}};
  };
  ui.root.render(h(InlineWorkflowsPanel,{project:{id:"p"},session:{id:"c"},request}));
  await tick();await tick();
  const button=name=>ui.box.all().find(el=>el.tagName==="BUTTON" && el.textContent===name);
  const click=async name=>{assert.ok(button(name),name);button(name).fire("click");await tick();};
  await click("查看上次重算");
  return {...ui,calls,button,click,images:()=>ui.box.all().filter(el=>el.tagName==="IMG").map(el=>el.attrs.src)};
}

test("additional figures use a read-only result request and reject another archive",async t=>{
  const extra={...chart,id:"2".repeat(32),version:"3".repeat(32),figureSha256:revision};
  let count=0;
  const ui=await show(t,chart,[extra],(args,scope)=>{
    assert.equal(args.figureOffset,0);
    assert.equal(args.resultId,id);
    return {...scope,resultId:id,archiveSha256:count++===0?"0".repeat(64):revision,
      figurePage:{figures:[extra],offset:0,nextOffset:null,total:1,partial:false}};
  });
  assert.equal(count,0);
  await ui.click("查看下一批图件");
  assert.match(ui.box.textContent,/与所选重算记录不符/);
  assert.equal(ui.images().length,2);
  await ui.click("查看下一批图件");
  assert.match(ui.box.textContent,/22222222/);
  assert.equal(ui.images().length,2);
  assert.ok(!ui.button("查看下一批图件"));
  await ui.click("返回首批图件");
  assert.doesNotMatch(ui.box.textContent,/22222222/);
});

test("only an explicit click projects both panels on one scale, originals stay downloadable",async t=>{
  const ui=await show(t);
  const original=ui.images();
  assert.equal(original.length,2);
  await ui.click("统一坐标");
  assert.match(ui.box.textContent,/辅助图/);
  assert.match(ui.box.textContent,/x \(s\)/);
  assert.deepEqual(ui.images(),[]);
  const dots=ui.box.all().filter(el=>el.tagName==="CIRCLE");
  assert.equal(dots.length,6);
  assert.equal(dots[1].attrs.cy,"129");
  assert.equal(dots[4].attrs.cy,"150");
  await ui.click("上下对照");
  await ui.click("恢复原坐标");
  assert.deepEqual(ui.images(),original);
  assert.deepEqual(ui.calls,["workflows-list","workflow-topology","workflow-recompute-result"]);
});

test("edited, legacy or malformed geometry cannot supply a shared projection",async t=>{
  for (const mod of [{edited:true},{sharedAxes:undefined},{method:"unknown"},
      {sharedAxes:{...axes,y:{label:"y",ticks:["9","3"]}}},
      {sharedAxes:{...axes,after:{...panel,points:[[78,NaN]]}}},
      {sharedAxes:{...axes,after:{...panel,lines:[[[78,210],[561,48]]]}}}]) {
    const ui=await show(t,{...chart,...mod});
    assert.equal(ui.button("统一坐标"),undefined);
    assert.equal(ui.images().length,2);
  }
});
