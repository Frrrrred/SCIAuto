import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{ResearchRevision}]=await loadShell("workspaces/research-revision.js");
const sha=bytes=>createHash("sha256").update(bytes).digest("hex");
const pdf=Buffer.from("%PDF-1.7\ncandidate\n%%EOF\n"), original=Buffer.from("%PDF-1.7\noriginal\n%%EOF\n");
const doc={kind:"typ",rev:3,versionId:"1".repeat(32),resultId:"2".repeat(32),workflowId:"series",
  workflowRevision:sha("flow")};
const version={kind:doc.kind,rev:doc.rev,versionId:doc.versionId};
const items=["main.typ","supp.typ"].map((file,index)=>({index,file,line:2,column:9,metric:"slope",
  kind:doc.kind,rev:doc.rev,versionId:doc.versionId,resultId:doc.resultId,dataSha256:sha("table"),literal:"2",after:"3",path:"means.csv",figureId:"4".repeat(32),inputs:{"series.csv":sha("raw")},
  context:"Slope = 2.",corrected:false}));
const options={...doc,beforePdfSha256:sha(original),snapshotSha256:sha("source"),items,undoRev:null};
const changes=items.map(({file,line,column,literal,after})=>({file,line,column,before:literal,after}));
const preview={...doc,mode:"correct",indices:[0],changes:changes.slice(0,1),beforePdf:original.toString("base64"),
  beforePdfSha256:sha(original),pdf:pdf.toString("base64"),pdfSha256:sha(pdf),reviewId:"a".repeat(32),
  snapshotSha256:sha("revised"),engine:"typst"};
const saved={...version,rev:4,pdfSha256:sha(pdf)};
const prefix="workflow-recompute-revision-";

async function panel(t,overrides={}) {
  const ui=mount(t),calls=[],returns=[],downloads=[];
  const responses={options:{options},preview:{preview},apply:{saved},...overrides};
  async function read(action,args) {
    assert.ok(action.startsWith(prefix));
    const step=action.slice(prefix.length);
    calls.push({step,args});
    const result=responses[step];
    if(result instanceof Error)throw result;
    return result;
  }
  async function settle() {
    await tick();
    // Crypto runs off-thread. Wait for the UI transition, except in the cancellation test.
    const delayed=responses.preview instanceof Promise;
    for(let attempt=0;!delayed && ui.find("role","status") && attempt<80;attempt++)await tick();
    await tick();
  }
  const button=(label,index=0)=>ui.box.all().filter(el=>el.tagName==="BUTTON" && el.textContent===label)[index];
  const click=async(label,index)=>{
    const el=button(label,index);
    assert.ok(el,"missing "+label+" in "+ui.box.textContent);assert.ok(!el.disabled,label);
    el.fire("click");await settle();
  };
  const render=async current=>{
    ui.root.render(h(ResearchRevision,{doc:current,read,back:()=>returns.push("back"),saved:v=>returns.push(v),
      downloads:{enqueueExport:(...args)=>{downloads.push(args);return true}},renderPage:async()=>({})}));
    await settle();
  };
  await render(doc);
  return {...ui,calls,returns,downloads,button,click,render,responses,settle,text:()=>ui.box.textContent};
}

test("manual-only numeric examples remain visible without a selection button",async t=>{
  const one={...items[0],manualReason:"比值需手动核对"};
  const ui=await panel(t,{options:{options:{...options,items:[one]}}});
  assert.match(ui.text(),/比值需手动核对/);
  assert.ok(!ui.button("选择修订"));
});

async function compile(ui) {
  await ui.click("选择修订");
  await ui.click("编译修订预览");
}

test("selection is opt-in, ordered, review-gated, and commits the checked preview only once",async t=>{
  const ui=await panel(t,{preview:{preview:{...preview,indices:[0,1],changes}}});
  assert.deepEqual(ui.calls,[{step:"options",args:version}]);
  assert.match(ui.text(),/Slope = 2\./);assert.match(ui.text(),/series.csv/);assert.match(ui.text(),/means.csv/);
  assert.ok(ui.button("编译修订预览").disabled);
  await ui.click("选择修订",1);await ui.click("选择修订");await ui.click("编译修订预览");
  const choice={...version,mode:"correct",indices:[0,1],snapshotSha256:options.snapshotSha256};
  assert.deepEqual(ui.calls[1],{step:"preview",args:choice});
  assert.match(ui.text(),/2 → 3/);
  assert.equal(ui.box.all().find(e=>e.tagName==="OBJECT").attrs.data,"data:application/pdf;base64,"+preview.pdf);
  assert.ok(ui.button("定位变化页"));
  assert.ok(ui.button("确认保存修订稿").disabled);
  ui.button("确认保存修订稿").fire("click");await ui.settle();assert.equal(ui.calls.length,2);
  await ui.click("下载候选 PDF");
  assert.deepEqual(Buffer.from(await ui.downloads[0][1].arrayBuffer()),pdf);
  await ui.click("已核对修订与版面");
  const save=ui.button("确认保存修订稿");
  assert.ok(!save.disabled);save.fire("click");save.fire("click");await ui.settle();
  assert.deepEqual(ui.calls.slice(2),[{step:"apply",args:{...choice,reviewId:preview.reviewId,
    pdfSha256:preview.pdfSha256,claimsChecked:true}}]);
  assert.deepEqual(ui.returns,[saved]);
});

test("abandoning the preview resets confirmation and never writes",async t=>{
  const ui=await panel(t);await compile(ui);
  await ui.click("已核对修订与版面");await ui.click("放弃预览");
  await ui.click("编译修订预览");assert.ok(ui.button("确认保存修订稿").disabled);
  await ui.click("放弃预览");await ui.click("返回科研成果");
  assert.deepEqual(ui.returns,["back"]);assert.ok(!ui.calls.find(r=>r.step==="apply"));
});

test("preview identity, positions, exact changes and both PDF digests must match",async t=>{
  const ui=await panel(t);await ui.click("选择修订");
  for(const bad of [{versionId:doc.resultId},{resultId:doc.versionId},{workflowRevision:sha("other")},
    {indices:[1]},{changes:[changes[1]]},{changes:[{...changes[0],after:"4"}]},
    {changes:[{...changes[0],line:3}]},{changes:[{...changes[0],column:10}]},
    {changes:[{...changes[0],before:"5"}]},{snapshotSha256:options.snapshotSha256},{mode:"undo"},
    {pdf:preview.beforePdf},{beforePdf:preview.pdf},{beforePdf:preview.pdf,beforePdfSha256:preview.pdfSha256},{pdfSha256:sha("wrong")},{reviewId:"invalid"}]){
    ui.responses.preview={preview:{...preview,...bad}};
    await ui.click("编译修订预览");
    assert.ok(ui.find("role","alert"));assert.ok(!ui.button("确认保存修订稿"));
    assert.ok(!ui.box.all().find(e=>e.tagName==="OBJECT"));
  }
  assert.ok(!ui.calls.find(r=>r.step==="apply"));
});

test("a write conflict invalidates the preview",async t=>{
  const ui=await panel(t,{apply:new Error("稿件已变化")});
  await compile(ui);await ui.click("已核对修订与版面");await ui.click("确认保存修订稿");
  assert.match(ui.text(),/稿件已变化/);assert.ok(!ui.button("确认保存修订稿"));
  assert.deepEqual(ui.returns,[]);
});

test("old asynchronous previews disappear on manuscript change",async t=>{
  const pending=Promise.withResolvers(),ui=await panel(t,{preview:pending.promise});
  await compile(ui);
  ui.responses.options={options:{...options,rev:4,items:items.map(item=>({...item,rev:4}))}};
  await ui.render({...doc,rev:4});pending.resolve({preview});await ui.settle();
  assert.ok(!ui.button("确认保存修订稿"));assert.ok(ui.button("编译修订预览").disabled);
});

test("invalid source evidence cannot offer a correction",async t=>{
  const ui=await panel(t,{options:{options:{...options,items:[{...items[0],inputs:{"raw.csv":"bad"}}]}}});
  assert.ok(ui.find("role","alert"));assert.ok(!ui.button("选择修订"));
  await ui.click("返回科研成果");assert.deepEqual(ui.returns,["back"]);
});

test("undo only restores the last chosen positions, as another reviewed revision",async t=>{
  const corrected=items.map(item=>({...item,corrected:true,original:"2",literal:"3",context:"Slope = 3."}));
  const undo={...options,items:corrected,undoRev:2,undoIndices:[1]};
  const candidate={...preview,mode:"undo",indices:[],changes:[{...changes[1],before:"3",after:"2"}]};
  const ui=await panel(t,{options:{options:undo},preview:{preview:candidate}});
  assert.ok(!ui.button("选择修订"));await ui.click("预览撤销上次修订");assert.match(ui.text(),/3 → 2/);
  assert.ok(ui.button("确认保存撤销稿").disabled);
  await ui.click("已核对修订与版面");await ui.click("确认保存撤销稿");
  assert.deepEqual(ui.calls[1].args,{...version,mode:"undo",indices:[],snapshotSha256:options.snapshotSha256});
  assert.deepEqual(ui.returns,[saved]);
});

test("unrequested undo positions cannot be saved",async t=>{
  const undo={...options,items:items.map(item=>({...item,corrected:true,original:"2",literal:"3",context:"Slope = 3."})),undoRev:2,undoIndices:[1]};
  const ui=await panel(t,{options:{options:undo},preview:{preview:{...preview,mode:"undo",indices:[],
    changes:[{...changes[0],before:"3",after:"2"}]}}});
  await ui.click("预览撤销上次修订");assert.ok(ui.find("role","alert"));
  assert.ok(!ui.button("确认保存撤销稿"));
});

test("a mismatched save receipt cannot be presented as success",async t=>{
  const ui=await panel(t,{apply:{saved:{...saved,rev:7}}});
  await compile(ui);await ui.click("已核对修订与版面");await ui.click("确认保存修订稿");
  assert.ok(ui.find("role","alert"));assert.deepEqual(ui.returns,[]);
  assert.ok(!ui.button("确认保存修订稿"));
});

test("even a valid table digest cannot bind a different result to this draft",async t=>{
  const ui=await panel(t,{options:{options:{...options,items:[{...items[0],resultId:doc.versionId}]}}});
  assert.ok(ui.find("role","alert"));assert.ok(!ui.button("选择修订"));
});
