import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
const [{LabWorkflowWorkspace}]=await loadShell("workspaces/lab-workspace.js");
const rev="f".repeat(64), hash="4".repeat(64),versionId="1".repeat(32),resultId="2".repeat(32),figureId="3".repeat(32);
const flow=(id="series",chatId="chat")=>({id,chatId,workflowRevision:rev,status:"complete",objective:"时序观测 "+id});
const selected={kind:"typ",rev:2,file:"main.typ",line:8,column:12,metric:"slope",literal:"2",after:"3",
  figureId,versionId,resultId,path:"means.csv",dataSha256:hash,inputs:{"series.csv":rev}};
const attachment={name:"chart.svg",id:figureId,version:resultId};
function graph(id="series") {
  const scope={workflowId:id,workflowRevision:rev},changedNodes=["means","verify"],checkedAt="2026-12-15T10:00:00Z";
  const steps=[{node:"means",inputs:["series.csv"],outputs:["means.csv"]},
    {node:"keep",inputs:["unrelated.csv"],outputs:[]},{node:"verify",inputs:["means.csv"],outputs:[]}];
  return {...scope,status:"complete",nodes:steps.map(s=>({id:s.node,tool:"sciauto_read_file",status:"done"})),edges:[],
    evidence:{...scope,format:"sciauto.workflow-evidence.v1",checkedAt,status:"changed",changedNodes},
    impact:{...scope,checkedAt,partial:false,changedNodes,pendingNodes:changedNodes,steps,bindings:[selected],
      changes:[{node:"means",path:"series.csv",status:"changed",role:"input"}],
      figures:[{id:figureId,path:"means.csv",node:"means",version:resultId,affected:true,role:"output"}],
      manuscripts:[{kind:"typ",rev:2,attachments:[attachment],bibliography:[]}]}
  };
}
const sourceReply={result:{id:resultId,workflowId:"series",workflowRevision:rev,createdAt:"2026-12-15T10:00:00Z",
  archiveSha256:hash,nodes:["means","verify"],kept:["keep"],outputs:[{path:"means.csv",beforeSha256:rev,afterSha256:hash}],
  comparison:{tables:[],figures:[]}},source:{versionId,resultId,inputs:selected.inputs,
  steps:[{id:"means",version:"3.11.16",transport:"host",codeSha256:hash},{id:"verify"}]}};
async function desk(t,{rows=[flow()],check=graph,source=sourceReply,writable=false,batch}={}) {
  const v=mount(t),calls=[],view={};
  async function request(op,{args}){
    calls.push(args);
    if(args.action==="workflows-list")return {workflows:rows,resultsBatchLimit:batch?5:undefined};
    if(args.action==="workflow-results-batch")return batch(args.flows);
    if(args.action==="workflow-topology")return args.includeImpact?check(args.workflowId):graph(args.workflowId);
    if(args.action==="workflow-recompute-result")return source;
    if(args.action==="blind-vault")return {ok:true};
    throw Error("unapproved "+args.action);
  }
  const settle=async()=>{await tick();await tick()};
  const render=async(chat="chat",bridge=request,project="p")=>{
    v.root.render(h(LabWorkflowWorkspace,{project:{id:project,role:writable?"owner":"reader"},session:{id:chat},writable,request:bridge,view}));
    await settle();
  };
  const action=title=>v.box.all().find(e=>e.tagName==="BUTTON" && e.textContent.trim()===title);
  const click=async title=>{const b=action(title); assert.ok(b,title); b.fire("click"); await settle()};
  await render();await click("科研成果");
  assert.ok(!calls.some(a=>a.includeImpact));
  return {...v,calls,click,action,render,request,text:()=>v.box.textContent,settle};
}

test("progress, ambiguous sources and incomplete attachment checks remain distinct",async t=>{
  const ui=await desk(t,{rows:[flow(),flow("later")],check:id=>{
    const data=graph(id), row=data.impact;
    if(id==="series"){
      row.attachmentScan={checked:513,total:513,batches:2};
      row.manuscripts[0].attachments=[{...attachment,ambiguous:true}];
    }else{
      row.partial=true; row.bindings=[]; row.manuscripts=[];
      row.attachmentScan={checked:510,total:513,batches:1};
    }
    return data;
  }});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/513 \/ 513.*2 批/);
  assert.match(ui.text(),/多个匹配/);
  assert.match(ui.text(),/510 \/ 513.*待核对 3/);
});

test("dependency issues in the results list explain why figures must be checked",async t=>{
  const check=id=>{
    const view=graph(id);
    view.evidence={...view.evidence,status:"unverified",dependencyIssues:[
      {node:"means",reason:id==="series"?"dynamic_input":"definition_changed",line:12}]};
    return view;
  };
  const ui=await desk(t,{check,rows:[flow(),flow("next")]});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/means.*第 12 行.*动态/);
  assert.match(ui.text(),/执行回执不一致/);
  assert.doesNotMatch(ui.text(),/main.typ|chart.svg|未发现新变化/);
  await ui.click("仅看待处理");
  assert.match(ui.text(),/第 12 行/);
});

test("retry only incomplete inspections and retain prior successes",async t=>{
  const ui=await desk(t,{rows:[flow(),flow("second")],batch:()=>({results:[graph(),null]})});
  await ui.click("核对本页成果");
  const from=ui.calls.length;
  await ui.click("仅重试未完成项");
  assert.deepEqual(ui.calls.slice(from).map(a=>a.workflowId),["second"]);
  assert.equal(ui.text().split("chart.svg").length-1,2);
  assert.ok(!ui.action("仅重试未完成项"));
});

test("figure pages keep the entire reference chain and do not read the graph again",async t=>{
  const ui=await desk(t,{check:id=>{
    const data=graph(id),figs=data.impact.figures;
    for(let i=1;i<=25;i++) figs.push({...figs[0],id:i.toString(16).padStart(8,"0")+"a".repeat(24)});
    return data;
  }});
  await ui.click("核对本页成果");
  const count=ui.calls.length;
  assert.match(ui.text(),/图件 1–25 \/ 26/);
  assert.doesNotMatch(ui.text(),/图 00000019/);
  await ui.click("下一页图件");
  assert.match(ui.text(),/图 00000019/);
  assert.match(ui.text(),/chart.svg/);
  await ui.click("series.csv");await ui.click("展开引用链");
  await ui.click("下一页引用");
  assert.match(ui.text(),/引用 26–26 \/ 26/);
  assert.equal(ui.calls.length,count);
});

const forget="清除本地核对记录",approve="确认清除记录";
function clearance(ui,reply,semanticSlotId=versionId,workflows=[]){
  const calls=[];
  const request=async(op,payload)=>{
    if(payload.args.action==="workflows-list")return {workflows,semanticSlotId};
    if(payload.args.action!=="workflow-forget-semantic-checkpoint")return ui.request(op,payload);
    calls.push([op,payload]);
    return reply;
  };
  return {calls,request};
}

test("an orphaned local record requires a second click, clears once and never reloads the workflow list",async t=>{
  const ui=await desk(t,{writable:true}),late=Promise.withResolvers();
  const {request,calls}=clearance(ui,late.promise);
  const lists=[];
  await ui.render("chat",(op,payload)=>{
    if(payload.args.action==="workflows-list")lists.push(payload.args);
    return request(op,payload);
  });
  assert.match(ui.text(),/没有已完成的流程/);
  await ui.click(forget);
  assert.match(ui.text(),/本账户.*本工程.*唯一.*不影响.*原件.*不可撤销/);
  await ui.click("取消清除");
  assert.deepEqual(calls,[]);
  await ui.click(forget);
  const submit=ui.action(approve);
  submit.fire("click");submit.fire("click");await ui.settle();
  assert.deepEqual(calls,[["lab-resources",{project:"p",op:"r18-front",args:{
    action:"workflow-forget-semantic-checkpoint",chat:"chat",expectedId:versionId,confirmed:true}}]]);
  late.resolve({ok:true,forgottenId:versionId});await ui.settle();
  assert.match(ui.text(),/本地核对记录已清除/);
  assert.ok(!ui.action(forget) && !ui.action(approve));
  assert.deepEqual(lists,[{action:"workflows-list",chat:"chat",includeSemanticSlot:true}]);
});

test("readers and malformed ids cannot initiate clearance and mismatched receipts require refresh",async t=>{
  const reader=await desk(t);
  const read=clearance(reader,{}).request,queries=[];
  await reader.render("chat",(op,payload)=>{
    if(payload.args.action==="workflows-list")queries.push(payload.args);
    return read(op,payload);
  });
  assert.deepEqual(queries,[{action:"workflows-list",chat:"chat"}]);
  assert.ok(!reader.action(forget));
  const ui=await desk(t,{writable:true});
  for(const id of [null,"a".repeat(31),"F".repeat(32),[versionId]]){
    await ui.render("chat",clearance(ui,{},id).request);
    assert.ok(!ui.action(forget));
  }
  for(const bad of [{forgottenId:versionId},{ok:true,forgottenId:resultId},{ok:false,forgottenId:versionId}]){
    const {request,calls}=clearance(ui,bad);
    await ui.render("chat",request);await ui.click(forget);await ui.click(approve);
    assert.match(ui.find("role","alert").textContent,/刷新清单/);
    assert.ok(!ui.action(approve));
    assert.equal(calls.length,1);
    await ui.click("刷新清单");
    assert.ok(ui.action(forget));
  }
});

test("a new project or chat invalidates a clearance confirmation and ignores the old receipt",async t=>{
  const ui=await desk(t,{writable:true}),late=Promise.withResolvers();
  const {request,calls}=clearance(ui,late.promise);
  await ui.render("chat",request);await ui.click(forget);
  const stale=ui.action(approve).events.click;
  await ui.render("next",request);
  assert.ok(!ui.action(approve));
  stale({preventDefault(){}});
  assert.equal(calls.length,0);
  await ui.click(forget);await ui.click(approve);
  await ui.render("next",request,"other");
  late.resolve({ok:true,forgottenId:versionId});await ui.settle();
  assert.ok(ui.action(forget) && !ui.action(approve));
  assert.doesNotMatch(ui.text(),/本地核对记录已清除/);
  assert.equal(calls.length,1);
});

test("refresh cancels confirmation for an unchanged slot and clearing preserves the checked results",async t=>{
  const ui=await desk(t,{writable:true});
  const {request}=clearance(ui,{ok:true,forgottenId:versionId},versionId,[flow()]);
  await ui.render("chat",request);
  await ui.click(forget);await ui.click("刷新清单");
  assert.ok(ui.action(forget) && !ui.action(approve));
  await ui.click("核对本页成果");
  assert.ok(ui.action("查看数值来源"));
  await ui.click(forget);await ui.click(approve);
  assert.ok(ui.action("查看数值来源"));
  assert.equal(ui.calls.filter(a=>a.includeImpact).length,1);
});

test("returning from a source or paper view preserves only this inspection's dataset filter",async t=>{
  const ui=await desk(t,{check:id=>{
    const g=graph(id);
    g.impact.figures.push({id:"b".repeat(32),version:resultId,node:"keep",role:"input",path:"unrelated.csv",affected:false});
    return g;
  }});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/图 bbbbbbbb/);
  await ui.click("series.csv");
  assert.doesNotMatch(ui.text(),/图 bbbbbbbb/);
  await ui.click("查看数值来源");await ui.click("返回科研成果");
  assert.doesNotMatch(ui.text(),/图 bbbbbbbb/);
  await ui.click("按论文查看");await ui.click("按数据查看");
  assert.doesNotMatch(ui.text(),/图 bbbbbbbb/);
  assert.equal(ui.calls.filter(a=>a.includeImpact).length,1);
  await ui.click("核对本页成果");
  assert.match(ui.text(),/图 bbbbbbbb/);
});

test("failed replies never expose stale claims or source receipts even if they contain valid old fields",async t=>{
  const ui=await desk(t,{check:id=>({...graph(id),ok:false})});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/无法核对/);
  assert.ok(!ui.action("查看数值来源"));
  const other=await desk(t,{source:{...sourceReply,ok:false}});
  await other.click("核对本页成果");await other.click("查看数值来源");
  assert.doesNotMatch(other.text(),/3.11.16/);
  assert.ok(other.find("role","alert"));
  await other.render("chat",async(op,payload)=>payload.args.action==="workflows-list"?
    {ok:false,workflows:[flow()]}:other.request(op,payload));
  assert.match(other.text(),/清单失败/);
  assert.ok(!other.action("核对本页成果"));
});

test("ambiguous figure identities and crossed input or output links cannot be offered as numerical evidence",async t=>{
  const rows=["duplicate","unknown","wrong","input"].map(id=>flow(id));
  const ui=await desk(t,{rows,check:id=>{
    const g=graph(id),figure=g.impact.figures[0];
    if(id==="duplicate")g.impact.figures.push({...figure});
    if(id==="unknown")figure.node="elsewhere";
    if(id==="wrong")figure.declaredPath="unrelated.csv";
    if(id==="input")Object.assign(figure,{role:"input",node:"verify"});
    return g;
  }});
  await ui.click("核对本页成果");
  assert.equal(ui.text().match(/无法核对/g)?.length,4);
  assert.ok(!ui.action("查看数值来源"));
});

test("changing the request bridge invalidates source detail and cannot lock the next inspection",async t=>{
  const wait=Promise.withResolvers(),old=Promise.withResolvers();
  let count=0;
  const ui=await desk(t,{check:id=>++count===2?old.promise:graph(id),source:wait.promise});
  await ui.click("核对本页成果");await ui.click("查看数值来源");
  await ui.render("chat",(...args)=>ui.request(...args));
  wait.resolve(sourceReply);await ui.settle();
  assert.doesNotMatch(ui.text(),/3.11.16|main.typ/);
  await ui.click("核对本页成果");
  await ui.render("chat",ui.request);
  await ui.click("核对本页成果");
  assert.match(ui.text(),/main.typ/);
  old.resolve({...graph(),ok:false});await ui.settle();
  assert.doesNotMatch(ui.text(),/无法核对/);
});

test("results page follows only the selected dataset to saved figures and confirmed claims, in both directions",async t=>{
  const ui=await desk(t);await ui.click("核对本页成果");
  assert.match(ui.text(),/待复核.*series.csv.*means.csv/);
  assert.match(ui.text(),/chart.svg.*main.typ.*8 行.*12 列/);
  assert.ok(ui.calls.find(a=>a.includeImpact).resultsOnly);
  assert.deepEqual(ui.calls.filter(a=>a.includeImpact).map(a=>[a.chat,a.workflowId,a.workflowRevision,a.verifyFiles]),
    [["chat","series",rev,true]]);
  await ui.click("unrelated.csv");
  assert.doesNotMatch(ui.text(),/chart.svg|main.typ/);
  await ui.click("series.csv");
  assert.match(ui.text(),/chart.svg/);
  await ui.click("按论文查看");
  assert.match(ui.text(),/main.typ.*series.csv/);
  await ui.click("查看数值来源");
  assert.equal(ui.calls.at(-1).versionId,versionId);
  assert.equal(ui.calls.at(-1).resultId,resultId);
  assert.match(ui.text(),/3.11.16/);
  assert.ok(!ui.action("预览采用"));
  await ui.click("返回科研成果");
  await ui.click("打开流程");
  assert.ok(ui.action("核对关联成果"));
  assert.ok(!ui.calls.some(a=>a.action==="workflow-node"));
});

test("the review list distinguishes accounted-for changes, stale evidence and other conversations",async t=>{
  const rows=[flow(),flow("old"),flow("foreign","someone"),{...flow("waiting"),status:"ready"}];
  const ui=await desk(t,{rows,check:id=>{
    const g=graph(id);
    if(id==="old"){g.impact.checkedAt="wrong";g.impact.figures[0].path="hidden.csv";}
    else {g.impact.pendingNodes=[];g.impact.figures[0].affected=false;g.impact.bindings=[];}
    return g;
  }});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/已采用.*未发现新变化/);
  assert.match(ui.text(),/无法核对/);
  assert.doesNotMatch(ui.text(),/hidden.csv/);
  assert.deepEqual(ui.calls.filter(a=>a.includeImpact).map(a=>a.workflowId),["series","old"]);
  await ui.click("仅看待处理");assert.doesNotMatch(ui.text(),/main.typ/);assert.match(ui.text(),/无法核对/);
});

test("missing version remains visible and no implicit inspection starts",async t=>{
  const ui=await desk(t,{rows:[{...flow(),workflowRevision:null}]});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/无法核对/);
  assert.equal(ui.calls.filter(a=>a.includeImpact).length,0);
});

test("a stale result never matches a manuscript via the path alone",async t=>{
  const source=structuredClone(sourceReply);
  source.result.outputs[0].afterSha256=rev;
  const ui=await desk(t,{source});
  await ui.click("核对本页成果");await ui.click("查看数值来源");
  assert.match(ui.text(),/来源.*不符/);
  assert.doesNotMatch(ui.text(),/3.11.16/);
});

test("a chat change cancels the rest of the scan and hides late results",async t=>{
  const pending=Promise.withResolvers();
  const ui=await desk(t,{rows:[flow(),flow("later")],check:()=>pending.promise});
  await ui.click("核对本页成果");await ui.render("other");
  pending.resolve(graph());await ui.settle();
  assert.doesNotMatch(ui.text(),/chart.svg|main.typ/);
  assert.equal(ui.calls.filter(a=>a.includeImpact).length,1);
});
test("readers can trace sources but only a writer can request numerical revisions",async t=>{
  const reader=await desk(t);
  await reader.click("核对本页成果");
  assert.ok(reader.action("查看数值来源"));assert.ok(!reader.action("修订论文数值"));
});

test("after correction the source remains linked, the pending count drops and revision is available for undo",async t=>{
  const ui=await desk(t,{writable:true,check:id=>{
    const g=graph(id),data=g.impact;
    data.figures[0].affected=false;data.pendingNodes=[];
    data.bindings=[{...selected,corrected:true,original:"2",literal:"3"}];
    return g;
  }});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/已修订/);assert.match(ui.text(),/待处理 0 个/);
  assert.doesNotMatch(ui.text(),/1 处数值差异/);
  await ui.click("按论文查看");await ui.click("修订论文数值");
  assert.deepEqual(ui.calls.at(-1),{action:"workflow-recompute-revision-options",workflowId:"series",
    workflowRevision:rev,chat:"chat",kind:"typ",rev:2,versionId});
  await ui.click("返回科研成果");assert.ok(ui.action("查看数值来源"));
});

test("correcting one linked value cannot hide unlinked candidates in the same manuscript",async t=>{
  const ui=await desk(t,{check:id=>{
    const g=graph(id),d=g.impact;
    d.pendingNodes=[];d.figures[0].affected=false;
    d.bindings=[{...selected,corrected:true,original:"2",literal:"3"}];
    d.manuscripts[0].numericReview={unlinked:1,partial:false};
    return g;
  }});
  await ui.click("核对本页成果");await ui.click("仅看待处理");
  assert.match(ui.text(),/1 处候选数字未关联/);
  assert.match(ui.text(),/已修订/);
  assert.doesNotMatch(ui.text(),/1 处数值差异/);
});

function branchedGraph(id,cycle=false){
  const g=graph(id),d=g.impact;
  d.steps=[
    {node:"verify",inputs:["means.csv","spread.csv","outside.csv"],outputs:["report.csv"]},
    {node:"spread",inputs:["clean.csv"],outputs:["spread.csv"]},
    {node:"means",inputs:["clean.csv"],outputs:["means.csv"]},
    {node:"prep",inputs:["series.csv"],outputs:["clean.csv","audit.csv"]},
    {node:"keep",inputs:["unrelated.csv"],outputs:["outside.csv"]},
  ];
  if(cycle)d.steps.unshift({node:"loop",inputs:["report.csv"],outputs:["clean.csv"]});
  g.nodes=d.steps.map(step=>({...g.nodes[0],id:step.node}));
  d.changedNodes=g.evidence.changedNodes=["prep","means","spread","verify"];
  d.pendingNodes=["prep","means","verify"];
  d.changes[0].node="prep";
  d.partial=cycle;
  const plot=(id,node,path)=>({...d.figures[0],id:id.repeat(32),node,path,affected:false});
  const spread=plot("a","spread","spread.csv"),audit=plot("b","prep","audit.csv"),outside=plot("c","keep","outside.csv");
  d.figures.push(spread,audit,outside);
  d.manuscripts[0].attachments.push({...attachment,id:spread.id,name:"range.svg"});
  d.manuscripts.push({kind:"tex",rev:4,attachments:[{...attachment,id:outside.id,name:"external.svg"}],bibliography:[]});
  return g;
}

test("unordered declarations trace both downstream branches and their shared paper once without new reads",async t=>{
  const ui=await desk(t,{check:id=>branchedGraph(id)});
  await ui.click("核对本页成果");
  const before=ui.calls.length;
  await ui.click("series.csv");
  assert.match(ui.text(),/chart.svg.*range.svg/);
  assert.doesNotMatch(ui.text(),/external.svg/);
  assert.match(ui.text(),/关联 4 个步骤 · 3 张图 · 1 份稿件/);
  await ui.click("展开引用链");
  const chain=ui.find("aria-label","声明引用链").textContent;
  assert.match(chain,/series\.csv → prep → clean\.csv、audit\.csv.*原记录已失效/);
  assert.match(chain,/clean\.csv → means → means\.csv.*待运行/);
  assert.match(chain,/clean\.csv → spread → spread\.csv.*已采用/);
  assert.match(chain,/means\.csv、spread\.csv → verify → report\.csv/);
  assert.match(chain,/means\.csv → 图 33333333 → Typst v2.*chart\.svg/);
  assert.doesNotMatch(chain,/outside\.csv|external\.svg|unrelated\.csv/);
  await ui.click("收起引用链");
  assert.ok(!ui.find("aria-label","声明引用链"));
  assert.equal(ui.calls.length,before);
});

test("the selected producer excludes sibling outputs and a new selection resets the expanded chain",async t=>{
  const ui=await desk(t,{check:id=>branchedGraph(id)});
  await ui.click("核对本页成果");await ui.click("clean.csv");
  assert.match(ui.text(),/关联 4 个步骤 · 2 张图 · 1 份稿件/);
  assert.doesNotMatch(ui.text(),/图 bbbbbbbb|external.svg/);
  await ui.click("展开引用链");
  assert.doesNotMatch(ui.find("aria-label","声明引用链").textContent,/audit\.csv|outside\.csv/);
  await ui.click("audit.csv");
  assert.ok(ui.action("展开引用链"));
  assert.match(ui.text(),/关联 1 个步骤 · 1 张图 · 0 份稿件/);
  assert.doesNotMatch(ui.text(),/chart\.svg|range\.svg/);
});

test("cycles and converging paths show each step once and flag incomplete evidence",async t=>{
  const ui=await desk(t,{check:id=>branchedGraph(id,true)});
  await ui.click("核对本页成果");await ui.click("series.csv");
  assert.match(ui.text(),/关联 5 个步骤 · 3 张图 · 1 份稿件/);
  assert.match(ui.text(),/证据不全/);
  await ui.click("展开引用链");
  const text=ui.find("aria-label","声明引用链").textContent;
  assert.equal(text.match(/→ verify →/g)?.length,1);
  assert.equal(text.match(/report\.csv → loop → clean\.csv/g)?.length,1);
});

test("a selected output excludes its siblings and an old literal stays visible",async t=>{
  const ui=await desk(t,{check:id=>{
    const g=graph(id),d=g.impact;
    d.steps[0].outputs.push("metadata.csv");
    d.pendingNodes=[];
    Object.assign(d.figures[0],{affected:false,path:"MEANS.csv",declaredPath:"means.csv"});
    d.bindings=[{...selected,path:"MEANS.csv"}];
    return g;
  }});
  await ui.click("核对本页成果");
  await ui.click("metadata.csv");
  assert.doesNotMatch(ui.text(),/main.typ|chart.svg/);
  await ui.click("series.csv");assert.match(ui.text(),/main.typ/);
  await ui.click("仅看待处理");assert.match(ui.text(),/1 处数值差异/);
  assert.match(ui.text(),/稿中 2.*采用时 3/);
});

test("historical attachments with several matches require review",async t=>{
  const ui=await desk(t,{check:id=>{
    const g=graph(id),d=g.impact;
    d.pendingNodes=[]; d.figures[0].affected=false; d.bindings=[];
    d.manuscripts[0].attachments=[{...attachment,version:versionId},{...attachment}];
    return g;
  }});
  await ui.click("核对本页成果");await ui.click("仅看待处理");
  assert.match(ui.text(),/历史图版/);assert.match(ui.text(),/多个匹配/);
  await ui.click("series.csv");await ui.click("展开引用链");
  assert.match(ui.text(),/关联 2 个步骤 · 1 张图 · 1 份稿件/);
  const chain=ui.find("aria-label","声明引用链").textContent;
  assert.match(chain,/chart\.svg.*历史图版/);
  assert.match(chain,/多个匹配/);
});

test("a correction flag cannot clear a numeric difference without matching the adopted value",async t=>{
  const ui=await desk(t,{check:id=>{
    const g=graph(id),d=g.impact;
    d.pendingNodes=[];d.figures[0].affected=false;
    d.bindings=[{...selected,corrected:true,original:"2"}];
    return g;
  }});
  await ui.click("核对本页成果");
  assert.match(ui.text(),/无法核对/);
  assert.doesNotMatch(ui.text(),/已修订/);
});

test("current servers check at most five same-chat receipts in one explicit read",async t=>{
  const rows=[flow("foreign","outside"),...Array.from({length:6},(_,i)=>flow("work"+i))];
  const batch=flows=>({results:flows.map(({workflowId},i)=>i===2?null:graph(workflowId))});
  const ui=await desk(t,{rows,batch});
  const sent=()=>ui.calls.filter(a=>a.action==="workflow-results-batch");
  assert.equal(sent().length,0);
  await ui.click("核对本页成果");
  assert.deepEqual(sent(),[{action:"workflow-results-batch",chat:"chat",flows:rows.slice(1,6).map(f=>({
    workflowId:f.id,workflowRevision:rev}))}]);
  assert.equal(ui.text().match(/无法核对/g)?.length,1);
  assert.equal(ui.text().match(/main.typ/g)?.length,4);
  await ui.click("下一页");assert.equal(sent().length,1);
  await ui.click("核对本页成果");
  assert.deepEqual(ui.calls.filter(a=>a.includeImpact).map(a=>a.workflowId),["work5"]);
});

test("batch conflicts and crossed workflow replies cannot trigger a silent retry or a good status",async t=>{
  const rows=[flow(),flow("second")];
  for (const batch of [()=>{throw Error("changed")},()=>({results:[graph("second"),graph()]})]) {
    const ui=await desk(t,{rows,batch});
    await ui.click("核对本页成果");
    assert.doesNotMatch(ui.text(),/chart.svg|main.typ/);
    assert.equal(ui.text().match(/无法核对/g)?.length,2);
    assert.ok(!ui.calls.some(a=>a.includeImpact));
  }
});

test("a completed batch cannot display receipts after changing conversations",async t=>{
  const wait=Promise.withResolvers();
  const ui=await desk(t,{rows:[flow(),flow("second")],batch:()=>wait.promise});
  await ui.click("核对本页成果");await ui.render("next");
  wait.resolve({results:[graph(),graph("second")]});await ui.settle();
  assert.equal(ui.calls.filter(a=>a.action==="workflow-results-batch").length,1);
  assert.doesNotMatch(ui.text(),/main.typ|chart.svg/);
});

test("pages are checked explicitly, incomplete replies never clear the review list",async t=>{
  const rows=Array.from({length:6},(_,i)=>flow("item"+i));
  const ui=await desk(t,{rows,check:id=>{
    const g=graph(id);
    if(id==="item0") g.impact.pendingNodes=["phantom"];
    if(id==="item1") g.impact.changedNodes=[];
    if(id==="item2") g.impact.bindings=[{...selected,inputs:null}];
    return g;
  }});
  await ui.click("核对本页成果");
  assert.equal(ui.calls.filter(a=>a.includeImpact).length,5);
  assert.equal(ui.text().match(/无法核对/g)?.length,3);
  await ui.click("下一页");
  assert.match(ui.text(),/item5/);assert.doesNotMatch(ui.text(),/main.typ/);
  assert.equal(ui.calls.filter(a=>a.includeImpact).length,5);
  await ui.click("核对本页成果");
  assert.equal(ui.calls.filter(a=>a.includeImpact).length,6);
});
