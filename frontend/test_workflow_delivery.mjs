import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{InlineWorkflowsPanel}]=await loadShell("../ui/dag-workflow.js");
const rev="f".repeat(64);
const nodes=["means","verify"].map(id=>({id,status:"done",tool:"sciauto_read_file"}));
const base={workflowId:"analysis",workflowRevision:rev,status:"complete",edges:[],nodes};
const evidence={format:"sciauto.workflow-evidence.v1",workflowId:"analysis",workflowRevision:rev,
  checkedAt:"2026-12-14T03:00:00+00:00",status:"verified",fileCount:2,
  nodes:nodes.map(({id})=>({id,tool:"sciauto_read_file",inputs:{[id+".csv"]:rev},outputs:{},inputSha:rev,operationId:rev,attempt:1}))};
const settle=async()=>{await tick();await tick();};

async function desk(t,first,again,{topology={},handler,writable=true,chatId,acceptDownload=true}={}) {
  const v=mount(t),calls=[],files=[];
  const request=async(op,{args})=>{
    assert.equal(op,"lab-resources");
    calls.push(args);
    if (args.action==="workflows-list") return {workflows:[{id:"analysis",workflowRevision:rev,status:"complete",doneCount:2,totalCount:2,chatId}]};
    if (handler && (args.action.startsWith("workflow-recompute") || args.action==="render-pdf-pages")) return handler(args);
    assert.equal(args.action,"workflow-topology");
    return args.verifyFiles ? again() : {...base,evidence:first,...topology};
  };
  const draw=async id=>{
    v.root.render(h(InlineWorkflowsPanel,{project:{id:"p"},session:{id},request,writable,showBuilder:true,
      downloads:{enqueueExport:(name,blob)=>{files.push({name,blob});return acceptDownload;}}}));
    await settle();
  };
  await draw("chat");
  const action=label=>v.box.all().find(e=>e.tagName==="BUTTON" && e.textContent===label);
  return {...v,draw,calls,files,action};
}

test("an unresolved input names only the verified step and line and prevents manifest export",async t=>{
  const issue={node:"means",reason:"undeclared_input",line:23,path:"private.csv"};
  const blocked={...evidence,status:"unverified",dependencyIssues:[issue]};
  const ui=await desk(t,blocked,()=>({...base,evidence}));
  assert.match(ui.box.textContent,/means.*第 23 行.*未声明/);
  assert.doesNotMatch(ui.box.textContent,/private.csv/);
  assert.ok(!ui.action("导出运行清单"));
  ui.action("重新核对").fire("click");await settle();
  assert.ok(ui.action("导出运行清单"));
  assert.doesNotMatch(ui.box.textContent,/第 23 行/);
});

test("unrecognized readers and unsupported programs require review without exposing arguments",async t=>{
  for(const [reason,message] of [["unsupported_reader",/读取方式/],["unsupported_program",/程序.*输入/]]) {
    const blocked={...evidence,status:"unverified",dependencyIssues:[{node:"means",reason,path:"private.bin"}]};
    const ui=await desk(t,blocked,()=>({...base,evidence:blocked}));
    assert.match(ui.box.textContent,message);
    assert.doesNotMatch(ui.box.textContent,/private.bin|已核对/);
    assert.ok(!ui.action("导出运行清单"));
  }
});

test("verified Python receipts explain the declared-file scope and preserve bounded package proofs",async t=>{
  const runtime={transport:"host",language:"python",packageRevision:rev,packageProofs:"v"+"b".repeat(16)};
  const tool="sciauto_run_python";
  const topology={...base,nodes:[{...nodes[0],tool},nodes[1]]};
  const run={...evidence,dependencyCoverage:"declared_files",nodes:[{...evidence.nodes[0],tool,runtime},evidence.nodes[1]]};
  const ui=await desk(t,run,()=>({...topology,evidence:run}),{topology});
  assert.match(ui.box.textContent,/仅.*声明.*文件/);
  ui.action("导出运行清单").fire("click");
  await settle();
  assert.deepEqual(JSON.parse(await ui.files[0].blob.text()),run);
  for(const override of [{packageProofs:"private"},{packageRevision:null},{packageProofs:runtime.packageProofs.repeat(33)},
                         {transport:"project_rpc"},{language:"r"}]){
    const invalid={...run,nodes:[{...run.nodes[0],runtime:{...runtime,...override}},run.nodes[1]]};
    const bad=await desk(t,invalid,()=>({...topology,evidence:invalid}),{topology});
    assert.ok(!bad.action("导出运行清单"));
  }
  const invalid={...run,dependencyCoverage:"private"};
  const bad=await desk(t,invalid,()=>({...topology,evidence:invalid}),{topology});
  assert.ok(!bad.action("导出运行清单"));
});

test("dependency warnings reject foreign steps and stale revisions",async t=>{
  for(const row of [{node:"private.csv",reason:"dynamic_input"},{node:"verify",reason:"private.csv"},
                     {node:"verify",reason:"dynamic_input",line:"private.csv"}]){
    const blocked={...evidence,status:"unverified",dependencyIssues:[row]};
    const ui=await desk(t,blocked,()=>({...base,evidence:blocked}));
    assert.doesNotMatch(ui.box.textContent,/private.csv/);
    assert.ok(!ui.action("导出运行清单"));
  }
});

test("checked manifest is downloaded only after another read of the same revision",async t=>{
  const ui=await desk(t,evidence,()=>({...base,evidence}));
  assert.match(ui.box.textContent,/已核对 2 个文件/);
  ui.action("导出运行清单").fire("click");
  await settle();
  assert.deepEqual(ui.calls.map(a=>a.action),["workflows-list","workflow-topology","workflow-topology"]);
  assert.equal(ui.calls.at(-1).verifyFiles,true);
  assert.equal(ui.calls.at(-1).workflowRevision,rev);
  assert.equal(ui.files.length,1);
  assert.match(ui.files[0].name,/analysis.*\.json$/);
  assert.deepEqual(JSON.parse(await ui.files[0].blob.text()),evidence);
});

test("invalid or overbroad receipts are never offered as verified downloads",async t=>{
  for (const override of [{tool:"sciauto_project_info"},{stdout:"private"},{inputs:{"foo.csv":"bad"}},{outputs:{"C:/data.csv":rev}},
                          {attempt:0},{inputSha:""}, {runtime:{fullPath:"private"}}]) {
    const broken={...evidence,nodes:[{...evidence.nodes[0],...override},evidence.nodes[1]]};
    const ui=await desk(t,broken,()=>({...base,evidence:broken}));
    assert.ok(!ui.action("导出运行清单"));
    assert.doesNotMatch(ui.box.textContent,/已核对/);
  }
});

test("a late data change replaces the success message and blocks export, without rerunning",async t=>{
  const changed={...evidence,status:"changed",changedNodes:["means","verify"]};
  const ui=await desk(t,evidence,()=>({...base,evidence:changed}));
  ui.action("导出运行清单").fire("click");
  await settle();
  assert.match(ui.box.textContent,/文件.*变化.*means.*verify/);
  assert.doesNotMatch(ui.box.textContent,/已核对 2 个文件|已完成 2\/2/);
  assert.match(ui.box.textContent,/已执行 2\/2/);
  assert.ok(ui.box.all().filter(e=>e.attrs["data-dag-status"]==="done" && e.textContent.includes("文件待核对")).length===2);
  assert.equal(ui.files.length,0);
  assert.ok(ui.action("重新核对"));
  assert.ok(!ui.calls.some(a=>a.action==="workflow-node"));
});

test("large inputs await an explicit read, and old or unrelated receipts cannot be exported",async t=>{
  const ui=await desk(t,{...evidence,status:"deferred"},()=>({...base,evidence:{...evidence,workflowRevision:"old"}}));
  assert.match(ui.box.textContent,/大文件/);
  ui.action("重新核对").fire("click");
  await settle();
  assert.equal(ui.files.length,0);
  assert.match(ui.box.textContent,/流程.*变化|版本不符/);
});

test("manual impact check connects the changed input to an older saved SVG without exporting",async t=>{
  const changed={...evidence,status:"changed",changedNodes:["means","verify"]};
  const impact={workflowId:"analysis",workflowRevision:rev,checkedAt:changed.checkedAt,
    changes:[{node:"means",role:"input",path:"series.csv",status:"changed"}],partial:true,
    figures:[{id:"chart",node:"means",version:"new",path:"means.csv",affected:true,role:"output"}],
    manuscripts:[{kind:"typ",rev:3,attachments:[{name:"result.svg",id:"chart",version:"old"}],
      bibliography:[{name:"sample.bib",rev:1,latest:2}]}]};
  const ui=await desk(t,changed,()=>({...base,evidence:changed,impact}));
  assert.equal(ui.calls.at(-1).includeImpact,undefined);
  ui.action("核对关联成果").fire("click");
  await settle();
  assert.equal(ui.calls.at(-1).includeImpact,true);
  assert.equal(ui.calls.at(-1).workflowRevision,rev);
  assert.match(ui.box.textContent,/series\.csv.*means\.csv.*待复核/);
  assert.match(ui.box.textContent,/Typst v3.*result\.svg.*历史图版/);
  assert.match(ui.box.textContent,/sample\.bib.*v1.*v2/);
  assert.match(ui.box.textContent,/部分/);
  assert.equal(ui.files.length,0);
  impact.workflowRevision="old";
  ui.action("核对关联成果").fire("click");
  await settle();
  assert.doesNotMatch(ui.box.textContent,/result\.svg/);
});

test("switching conversations invalidates an in-flight download",async t=>{
  const pending=Promise.withResolvers();
  const ui=await desk(t,evidence,()=>pending.promise);
  ui.action("导出运行清单").fire("click");
  await ui.draw("other");
  pending.resolve({...base,evidence});
  await settle();
  assert.equal(ui.files.length,0);
});

const reviewId="1".repeat(32), resultId="2".repeat(32), attachment="3".repeat(32);
const pngData=btoa('<svg xmlns="http://www.w3.org/2000/svg"><text>sample</text></svg>');
const changed={...evidence,status:"changed",changedNodes:["means","verify"]};
const topology={nodes:[{id:"means",tool:"sciauto_run_python",status:"done"},nodes[1],
  {id:"control",tool:"sciauto_read_file",status:"done"}]};
const plan={reviewId,workflowId:"analysis",workflowRevision:rev,kept:["control"],protectedFiles:["means.csv"],
  changes:[{node:"means",path:"series.csv",role:"input",status:"changed"}],bytes:39,
  figures:[{id:attachment,version:reviewId,path:"means.csv"}],
  nodes:[{id:"means",tool:"sciauto_run_python",inputs:["series.csv"],outputs:["means.csv"],environment:"local",code:"print(42)"},
    {id:"verify",tool:"sciauto_read_file",inputs:["means.csv"],outputs:[],environment:"local"}]};
const sample=btoa("PK\x03\x04demo");
const sha=await import("node:crypto").then(({createHash})=>createHash("sha256").update(atob(sample)).digest("hex"));
const result={id:resultId,workflowId:"analysis",workflowRevision:rev,createdAt:changed.checkedAt,nodes:["means","verify"],
  kept:["control"],outputs:[{path:"means.csv",beforeSha256:rev,afterSha256:"b".repeat(64)}],archiveSha256:sha,
  comparison:{tables:[{path:"means.csv",status:"changed",beforeRows:3,afterRows:3,
    changes:[{row:2,column:"y",before:"5",after:"6.5",delta:"1.5"}],truncated:true}],
    figures:[{id:attachment,path:"means.csv",version:reviewId,status:"changed",edited:true,
      oldSvg:pngData,newSvg:pngData,stats:[{name:"slope",before:"2",after:"3",delta:"1"}]}],partial:true}};
const returned={...topology,lastRecompute:{id:resultId,createdAt:changed.checkedAt}};
const preview="预览选择性重算",confirmRun="确认重算",download="下载对比包",reopen="查看上次重算";
const runUI=(t,handler,props={})=>desk(t,changed,()=>({...base,evidence:changed,...topology}),
  {topology,handler,...props});
async function click(ui,name) {
  const target=ui.action(name);
  assert.ok(target,name);
  target.fire("click");await settle();
}

test("the recompute confirmation shows original Python and refuses a changed route",async t=>{
  const execution={transport:"host",identity:"b".repeat(64),requestedSec:25,timeoutSec:25};
  const script={...plan.nodes[0],originalVersion:"3.12.4",execution,launcherStamp:execution.identity};
  const ui=await runUI(t,()=>({plan:{...plan,nodes:[script,plan.nodes[1]]}}));
  await click(ui,preview);
  assert.match(ui.box.textContent,/3\.12\.4/);
  assert.match(ui.box.textContent,/25 秒/);
  assert.match(ui.box.textContent,/bbbbbbbb/);
  await click(ui,"取消");
  execution.transport="project_rpc";
  await click(ui,preview);
  assert.ok(!ui.action(confirmRun));
  assert.equal(ui.calls.filter(a=>a.action==="workflow-recompute").length,0);
});

test("package versions are reviewable before recomputation and missing baselines are explicit",async t=>{
  const script={...plan.nodes[0],packages:["numpy","pandas"],packageRevision:"c".repeat(64),downstream:["verify"]};
  const ui=await runUI(t,()=>({plan:{...plan,nodes:[script,...plan.nodes.slice(1)]}}));
  await click(ui,preview);
  assert.match(ui.box.textContent,/依赖包.*numpy.*pandas.*cccccccc/);
  assert.match(ui.box.textContent,/确认后.*脚本运行前.*核对/);
  assert.match(ui.box.textContent,/下游步骤.*verify/);
  await click(ui,"取消");
  delete script.packageRevision;
  delete script.downstream;
  await click(ui,preview);
  assert.match(ui.box.textContent,/原回执未记录依赖包版本/);
  assert.equal(ui.calls.filter(a=>a.action==="workflow-recompute").length,0);
});

test("an inconsistent downstream list cannot authorize a review",async t=>{
  const script={...plan.nodes[0],packages:["numpy"],packageRevision:rev,downstream:["verify","verify"]};
  const ui=await runUI(t,()=>({plan:{...plan,nodes:[script,...plan.nodes.slice(1)]}}));
  await click(ui,preview);
  assert.ok(!ui.action(confirmRun));
});

test("distribution evidence and manual intermediate versions show exactly which data the copy consumes",async t=>{
  const script={...plan.nodes[0],packages:["numpy","pandas"],packageRevision:rev,downstream:["verify"],
    packageProofs:"v"+"a".repeat(16)+"m"+"b".repeat(16)};
  const source={path:"means.csv",producer:"means",consumers:["verify"],source:"working",
    workingSha256:"d".repeat(64),recordedSha256:"e".repeat(64)};
  const ui=await runUI(t,()=>({plan:{...plan,nodes:[script,plan.nodes[1]],modifiedOutputs:["means.csv"],
    verifiedOutputs:{"means.csv":source.recordedSha256},outputBaselines:[source]}}));
  await click(ui,preview);
  assert.match(ui.box.textContent,/有版本记录.*numpy/);
  assert.match(ui.box.textContent,/未找到版本元数据.*pandas/);
  assert.match(ui.box.textContent,/来源未确认.*dddddddd/);
  assert.match(ui.box.textContent,/verify.*使用.*means.*新输出/);
  await click(ui,"取消");
  script.packageProofs="m";
  await click(ui,preview);
  assert.ok(!ui.action(confirmRun));
  delete script.packageProofs;
  source.source="adopted";
  await click(ui,preview);
  assert.ok(!ui.action(confirmRun));
});

test("manual correction is opt-in per review and visible again before replacement",async t=>{
  const source={path:"means.csv",producer:"means",consumers:["verify"],source:"working",
    workingSha256:rev,recordedSha256:"e".repeat(64)};
  const edited={...result,outputs:[{...result.outputs[0],recordedSha256:source.recordedSha256,manualCorrection:true}]};
  const ui=await runUI(t,args=>args.action==="workflow-recompute-preview"?{plan:{...plan,modifiedOutputs:["means.csv"],
    verifiedOutputs:{"means.csv":source.recordedSha256},outputBaselines:[source]}}:
    args.action==="workflow-recompute"?{result:edited}:{change:reviewed});
  await click(ui,preview);
  await click(ui,"标记为人工修正");await click(ui,"取消");
  await click(ui,preview);
  await click(ui,"标记为人工修正");await click(ui,"取消人工修正标记");
  await click(ui,"标记为人工修正");await click(ui,confirmRun);
  assert.deepEqual(ui.calls.find(a=>a.action==="workflow-recompute").approval.manualCorrections,["means.csv"]);
  assert.match(ui.box.textContent,/原件已标记为人工修正/);
  await click(ui,"预览采用");
  assert.match(ui.box.textContent,/将备份并替换人工修正文件.*means.csv/);
  const older=await runUI(t,args=>args.approval?{result}:{plan:{...plan,modifiedOutputs:["means.csv"],
    verifiedOutputs:{"means.csv":source.recordedSha256},outputBaselines:[source]}});
  await click(older,preview);await click(older,"标记为人工修正");await click(older,confirmRun);
  assert.match(older.box.textContent,/人工修正标记与确认内容不符/);
  assert.ok(!older.action("预览采用"));
});

test("the confirmation identifies affected outputs and saved attachments before dispatch",async t=>{
  const impact={outputs:["means.csv"],papers:[{kind:"typ",rev:4,attachments:["panel.svg"],ambiguous:["panel.svg"]}],
    partial:true,attachmentScan:{checked:513,total:513,batches:2}};
  const ui=await runUI(t,()=>({plan:{...plan,impact}}));
  await click(ui,preview);
  assert.match(ui.box.textContent,/影响范围.*means.csv.*Typst v4.*panel.svg/);
  assert.match(ui.box.textContent,/来源不唯一.*panel.svg/);
  assert.match(ui.box.textContent,/513.*513.*2 批/);
  assert.match(ui.box.textContent,/部分关联未能核对/);
  assert.equal(ui.calls.filter(a=>a.action==="workflow-recompute").length,0);
});

test("large references warn before confirmation without granting tool access",async t=>{
  const ui=await runUI(t,()=>({plan:{...plan,largeReferences:["means.csv"]}}));
  await click(ui,preview);
  assert.match(ui.box.textContent,/脚本.*核验上限.*means\.csv/);
  assert.equal(ui.calls.filter(a=>a.action==="workflow-recompute").length,0);
});

test("review includes the complete scope and code, cancellation consumes no execution",async t=>{
  const ui=await runUI(t,()=>({plan}));
  await click(ui,preview);
  assert.deepEqual(ui.calls.at(-1),{action:"workflow-recompute-preview",workflowId:"analysis",chat:"chat",workflowRevision:rev});
  for(const part of ["series.csv","means.csv","control","verify","临时目录","本机","仅执行","print(42)","保留","原件"])
    assert.ok(ui.box.textContent.includes(part),part);
  assert.match(ui.box.textContent,/39 字节/);
  await click(ui,"取消");
  assert.equal(ui.action(confirmRun),undefined);
  assert.equal(ui.calls.length,3);
  assert.ok(ui.action(preview));
});

test("one explicit confirmation runs the reviewed nodes and renders numeric and SVG comparisons",async t=>{
  const pending=Promise.withResolvers();
  const ui=await runUI(t,args=>args.action==="workflow-recompute-preview"?{plan}:pending.promise);
  await click(ui,preview);
  const confirm=ui.action(confirmRun);
  confirm.fire("click");confirm.fire("click");
  await settle();
  assert.equal(ui.calls.length,4);
  assert.deepEqual(ui.calls.at(-1),{action:"workflow-recompute",chat:"chat",workflowId:"analysis",workflowRevision:rev,
    approval:{reviewId,nodes:["means","verify"]}});
  pending.resolve({result});await settle();
  assert.match(ui.box.textContent,/means\.csv.*第 2 行.*y.*5.*6\.5.*1\.5/);
  assert.match(ui.box.textContent,/斜率.*2.*3/);
  assert.match(ui.box.textContent,/人工编辑/);
  assert.match(ui.box.textContent,/部分/);
  assert.ok(ui.action(download));
  assert.ok(!ui.action("导出运行清单"));
  const images=ui.box.all().filter(el=>el.tagName==="IMG");
  assert.deepEqual(images.map(el=>el.attrs.src),Array(2).fill("data:image/svg+xml;base64,"+pngData));
  assert.match(ui.box.textContent,/坐标范围.*刻度/);
  for (const image of images) assert.match(image.attrs.style,/background-color:\s*#fff/);
  await click(ui,"上下对照");
  assert.ok(ui.action("并排对照"));
  assert.equal(ui.calls.length,4);
  assert.equal(ui.files.length,0);
});

test("a manually edited result is distinguished from the last executed output before and after approval",async t=>{
  const edited={...result,outputs:[{...result.outputs[0],recordedSha256:"c".repeat(64)}]};
  const ui=await runUI(t,args=>args.approval?{result:edited}:{plan:{...plan,modifiedOutputs:["means.csv"]}});
  await click(ui,preview);
  assert.match(ui.box.textContent,/means\.csv 已偏离上次运行结果/);
  await click(ui,confirmRun);
  assert.match(ui.box.textContent,/means\.csv 已偏离上次运行结果/);
  assert.match(ui.box.textContent,/按重算前的工作文件对比/);
});

test("long regression estimates offer concise previews and preserve all original decimals",async t=>{
  const value="-0."+"3".repeat(60);
  const figure={...result.comparison.figures[0],stats:[{name:"intercept",before:"1",after:value,delta:"-1."+"3".repeat(60)}]};
  const precise={...result,comparison:{...result.comparison,figures:[figure]}};
  const ui=await runUI(t,args=>args.approval?{result:precise}:{plan});
  await click(ui,preview);await click(ui,confirmRun);
  const disclosure=ui.box.all().find(el=>el.tagName==="DETAILS" && el.textContent.includes(value));
  assert.ok(disclosure);
  assert.match(disclosure.all().find(el=>el.tagName==="SUMMARY").textContent,/截距.*≈-0\.33333333/);
});

test("inconsistent plans, changed revision and wrong channel cannot authorize or display another result",async t=>{
  for (const bad of [{reviewId:""},{workflowRevision:"other"},{nodes:[]},{nodes:[plan.nodes[0],plan.nodes[0]]},
    {nodes:plan.nodes.slice(0,1)},{nodes:[{...plan.nodes[0],code:""},plan.nodes[1]]},
    {nodes:[{...plan.nodes[0],environment:"remote"},plan.nodes[1]]}]) {
    const ui=await runUI(t,()=>({plan:{...plan,...bad}}));
    await click(ui,preview);
    assert.ok(!ui.action(confirmRun));
    assert.ok(ui.box.all().some(el=>el.attrs.role==="alert"&&el.textContent.includes("重算")));
  }
  const ui=await runUI(t,args=>args.approval?{result:{...result,workflowRevision:"other"}}:{plan});
  await click(ui,preview);await click(ui,confirmRun);
  assert.ok(!ui.action(download));
  assert.ok(!ui.action(confirmRun));
  assert.equal(ui.calls.length,4);
});

test("after approval fails, a fresh review is required and no retry is submitted",async t=>{
  const ui=await runUI(t,args=>{
    if(args.approval)throw Error("输入已改变，请重新核对");
    return {plan};
  });
  await click(ui,preview);await click(ui,confirmRun);
  assert.match(ui.box.textContent,/输入已改变/);
  assert.ok(!ui.action(confirmRun));
  assert.deepEqual(ui.calls.filter(c=>c.approval).length,1);
  await click(ui,preview);
  assert.ok(ui.action(confirmRun));
});

test("review disappears on conversation switch and is absent without ownership or writes",async t=>{
  for(const props of [{writable:false},{chatId:"other"}]){
    const ui=await runUI(t,()=>({plan}),props);
    assert.ok(!ui.action(preview));
  }
  const late=Promise.withResolvers();
  const ui=await runUI(t,()=>late.promise);
  await click(ui,preview);
  await ui.draw("other");
  late.resolve({plan});await settle();
  assert.ok(!ui.action(confirmRun));
});

test("a saved comparison opens without rerunning, downloads only the matching verified archive",async t=>{
  const archive={resultId,name:"analysis.zip",base64:sample,sha256:sha};
  const ui=await runUI(t,args=>args.download?archive:{result},{topology:returned});
  assert.equal(ui.calls.length,2);
  await click(ui,reopen);
  assert.equal(ui.calls.at(-1).resultId,resultId);
  for(const bad of [{resultId:reviewId},{sha256:rev},{base64:btoa("PK\x03\x04other")}]){
    Object.assign(archive,bad);
    await click(ui,download);
    assert.equal(ui.files.length,0);
    Object.assign(archive,{resultId,sha256:sha,base64:sample});
  }
  await click(ui,download);
  for(let i=0;i<50&&!ui.files.length;i++)await tick(10);
  assert.equal(ui.files.length,1);
  assert.equal(await ui.files[0].blob.text(),atob(sample));
  assert.equal(ui.calls.filter(c=>c.action==="workflow-recompute").length,0);
});

test("active workflows, stale scopes and late archive responses never enable unintended dispatch",async t=>{
  const active=await runUI(t,()=>({plan}),{topology:{...topology,status:"running"}});
  assert.ok(!active.action(preview));
  const pending=Promise.withResolvers();
  const saved=await runUI(t,args=>args.download?pending.promise:{result},{topology:returned,writable:false});
  assert.ok(!saved.action(preview));
  await click(saved,reopen);
  await click(saved,download);
  await saved.draw("other");
  pending.resolve({resultId,name:"analysis.zip",base64:sample,sha256:sha});
  await settle();
  assert.equal(saved.files.length,0);
});

test("missing historical output or unavailable plot cannot be described as regenerated",async t=>{
  const historical={...result,outputs:[{...result.outputs[0],beforeSha256:null}],
    comparison:{partial:true,tables:[],figures:[{...result.comparison.figures[0],status:"unavailable",
      notice:"原图无法核对",stats:[],oldSvg:"",newSvg:""}]}};
  const ui=await runUI(t,()=>({result:historical}),{topology:returned});
  await click(ui,reopen);
  assert.match(ui.box.textContent,/缺少原件/);
  assert.match(ui.box.textContent,/原图无法核对/);
  assert.doesNotMatch(ui.box.textContent,/新图按原始/);
  assert.equal(ui.box.all().filter(el=>el.tagName==="IMG").length,0);
});

const versionId="9".repeat(32), scope7={workflowId:"analysis",workflowRevision:rev};
const reviewed={...scope7,reviewId,sourceId:resultId,intent:"adopt",recovery:false,
  files:[{...result.outputs[0],beforeBytes:20,afterBytes:21}],
  updates:{figures:[{id:attachment,path:"means.csv",notice:"保留手工编辑"}],partial:false,
    manuscripts:[{kind:"typ",rev:8,attachments:[{name:"chart.svg",id:attachment,notice:"附件与原图内容一致"}]}]}};
const version={...scope7,id:versionId,createdAt:changed.checkedAt,sourceId:resultId,intent:"adopt",
  files:reviewed.files,status:"done"};
const changedLarge={...result,comparison:{...result.comparison,tables:[
  {...result.comparison.tables[0],changedRows:100000,changedCells:120000}]}};
const versionAPI=args=>{
  if(args.action==="workflow-recompute-versions") return {...scope7,versions:[version],more:false};
  if(args.action==="workflow-recompute-change-preview") return {change:reviewed};
  if(args.action==="workflow-recompute-change") return {version};
  return {result:changedLarge};
};

const older={...version,sourceId:"4".repeat(32)};
const source={versionId:older.id,resultId:older.sourceId,inputs:{"series.csv":rev},
  steps:[{id:"means",codeSha256:rev,transport:"host",version:"3.11.16"},{id:"verify"}]};
const oldReply={result:{...result,id:older.sourceId},source};
function pastAPI(response=oldReply) {
  return args=>{
    if(args.action.endsWith("-versions")) return {...scope7,versions:[older],more:false};
    if(args.download) return {resultId:older.sourceId,sha256:sha,name:"source.zip",base64:sample};
    return args.versionId ? response : {result};
  };
}

test("the selected adoption opens its own read-only source and preserves the latest comparison",async t=>{
  const ui=await runUI(t,pastAPI(),{topology:returned});
  await click(ui,"成果版本");
  await click(ui,"查看来源对比");
  assert.equal(ui.calls.at(-1).resultId,older.sourceId);
  assert.ok(!ui.action("+ 新增节点"),"editing hidden during historical comparison");
  assert.ok(!ui.action("重新核对"),"live checks hidden in the snapshot");
  assert.equal(ui.calls.at(-1).versionId,older.id);
  assert.match(ui.box.textContent,/series\.csv.*means.*3\.11\.16/);
  assert.ok(!ui.action("预览采用"));
  await click(ui,download);
  assert.equal(ui.files[0].name,"source.zip");
  assert.equal(ui.calls.at(-1).versionId,older.id);
  await click(ui,"返回成果版本");
  await click(ui,"关闭版本");
  await click(ui,reopen);
  assert.equal(ui.calls.at(-1).resultId,resultId);
  assert.ok(ui.action("预览采用"));
});

test("a mismatched historical source never exposes an unrelated comparison or hides backups",async t=>{
  for (const bad of [{...oldReply,source:{...source,versionId:resultId}},
      {...oldReply,result:{...oldReply.result,outputs:[{...result.outputs[0],afterSha256:rev}]}},
      {...oldReply,source:{...source,steps:[{id:"wrong"}]}},{result:oldReply.result}]) {
    const ui=await runUI(t,pastAPI(bad),{topology:returned,writable:false});
    await click(ui,"成果版本");
    await click(ui,"查看来源对比");
    assert.ok(ui.action("下载原件备份"));
    assert.match(ui.box.textContent,/来源.*不符/);
    assert.ok(!ui.action(download));
  }
});

test("adoption displays linked updates, cancellation writes nothing, confirmation is single use",async t=>{
  const ui=await runUI(t,versionAPI,{topology:returned});
  await click(ui,reopen);
  assert.match(ui.box.textContent,/100,000 行.*120,000 个单元格/);
  await click(ui,"预览采用");
  assert.match(ui.box.textContent,/保留手工编辑.*Typst v8.*chart\.svg.*附件与原图/);
  assert.equal(ui.box.all().filter(el=>el.tagName==="IMG").length,2);
  await click(ui,"取消");
  assert.equal(ui.calls.filter(x=>x.action==="workflow-recompute-change").length,0);
  await click(ui,"预览采用");
  const btn=ui.action("备份并确认采用");
  btn.fire("click");btn.fire("click");await settle();
  const changes=ui.calls.filter(x=>x.action==="workflow-recompute-change");
  assert.equal(changes.length,1);
  assert.deepEqual(changes[0],{...scope7,action:"workflow-recompute-change",chat:"chat",intent:"adopt",sourceId:resultId,
    approval:{reviewId,paths:["means.csv"]}});
  assert.match(ui.box.textContent,/已采用.*原始执行回执/);
  await click(ui,"成果版本");
  assert.match(ui.box.textContent,/means\.csv/);
  assert.ok(ui.action("下载原件备份"));
  assert.ok(ui.action("预览恢复"));
});

test("older revisions are download-only, a mismatched receipt is rejected",async t=>{
  const old={...version,workflowRevision:"3".repeat(64)};
  const ui=await runUI(t,args=>args.action.endsWith("-versions")?
    {...scope7,versions:[old],more:false}:{versionId:attachment,sha256:sha,name:"wrong.zip",base64:sample},
    {topology:{...topology,lastVersion:old}});
  await click(ui,"成果版本");
  assert.match(ui.box.textContent,/旧流程版本/);
  assert.ok(!ui.action("预览恢复"));
  await click(ui,"下载原件备份");
  assert.equal(ui.files.length,0);
  assert.match(ui.box.textContent,/备份编号或摘要/);
});

test("read-only session exposes copies but never adoption or restore",async t=>{
  const ui=await runUI(t,versionAPI,{topology:{...returned,lastVersion:version},writable:false});
  await click(ui,reopen);
  assert.ok(!ui.action("预览采用"));
  await click(ui,"关闭对比");
  await click(ui,"成果版本");
  assert.ok(!ui.action("预览恢复"));
  assert.ok(ui.action("下载原件备份"));
});

test("preview from another scope, file or comparison cannot arm confirmation",async t=>{
  let invalid;
  const ui=await runUI(t,args=>args.action.endsWith("change-preview")?{change:invalid}:versionAPI(args),{topology:returned});
  for (const mod of [{sourceId:attachment},{workflowRevision:"z"},{files:[]},
    {files:[{...reviewed.files[0],path:"raw/series.csv"}]},{files:[{...reviewed.files[0],afterSha256:rev}]}]){
    invalid={...reviewed,...mod};
    if (!ui.action("预览采用")) await click(ui,reopen);
    await click(ui,"预览采用");
    assert.ok(!ui.action("备份并确认采用"));
  }
});


const issuedId="a".repeat(32), issuedVersion="d".repeat(32);
const sha64=async data=>(await import("node:crypto")).createHash("sha256").update(atob(data)).digest("hex");
const previewPDF=btoa("%PDF-1.7\nfixture\n%%EOF\n"), pdfSha256=await sha64(previewPDF);
const newSvg=btoa("<svg xmlns='http://www.w3.org/2000/svg'><text>after</text></svg>");
const chart8={stats:result.comparison.figures[0].stats,id:attachment,version:reviewId,path:"means.csv",status:"update",oldSvg:pngData,newSvg,
  oldSha256:await sha64(pngData),newSha256:await sha64(newSvg),notice:"候选图与当前图不同。"};
const issued={source:rev,id:issuedId,version:issuedVersion,sha256:chart8.newSha256};
const paper8={kind:"typ",rev:1,attachments:[{name:"chart.svg",id:attachment,status:"update",
  notice:"附件与原图一致",sha256:chart8.oldSha256}]};
const preview8={...scope7,versionId,resultId,archiveSha256:sha,claims:{hits:[],count:0,files:["main.typ"],partial:false,truncated:false},kind:"typ",rev:1,reviewId,names:["chart.svg"],pdf:previewPDF,pdfSha256,
  snapshotSha256:rev,engine:"fixture",updates:[{name:"chart.svg",target:"chart.svg",figureId:issuedId,
    originalId:attachment,originalVersion:reviewId,dataPath:"means.csv",dataSha256:rev,
    version:issuedVersion,oldSha256:chart8.oldSha256,newSha256:chart8.newSha256}]};
function releaseAPI({adopted=false,preview=preview8,changed=false}={}){
  return args=>{
    if(args.action.endsWith("-publication")) return {publication:{...scope7,resultId,versionId,archiveSha256:sha,partial:false,
      figures:[{...chart8,...(adopted?{adopted:issued}:{reviewId})}],manuscripts:[paper8]}};
    if(args.action.endsWith("-figure-apply")){
      adopted=true;
      return {versionId,figureId:attachment,figure:issued};
    }
    if(args.action.endsWith("-paper-preview"))return {preview};
    if(args.action.endsWith("-paper-apply"))return {saved:{kind:"typ",rev:2,pdfSha256,versionId}};
    return versionAPI(args);
  };
}
async function publishing(t,handler){
  const ui=await runUI(t,handler,{topology:{...returned,lastVersion:version}});
  await click(ui,"成果版本");
  await click(ui,"图件与论文");
  await settle();
  return ui;
}
async function ready8(ui,label){
  for(let i=0;i<60&&!ui.action(label);i++)await tick(10);
  assert.ok(ui.action(label),label+" "+ui.box.textContent.slice(-300));
}
test("figure branch, full paper preview and final acceptance use three separate decisions",async t=>{
  const ui=await publishing(t,releaseAPI());
  await ready8(ui,"采用为独立新图");
  assert.ok(!ui.action("确认保存新稿"));
  await click(ui,"采用为独立新图");
  await click(ui,"取消采用");
  assert.equal(ui.calls.filter(a=>a.action.endsWith("figure-apply")).length,0);
  await click(ui,"采用为独立新图");
  await click(ui,"确认采用新图");
  await ready8(ui,"编译整篇预览");
  assert.match(ui.box.textContent,/已采用新图/);
  assert.equal(ui.calls.filter(a=>a.action.endsWith("figure-apply")).length,1);
  await click(ui,"编译整篇预览");
  await ready8(ui,"确认保存新稿");
  const pdf=ui.box.all().find(n=>n.tagName==="OBJECT");
  assert.equal(pdf.attrs.data,"data:application/pdf;base64,"+previewPDF);
  assert.equal(ui.calls.filter(a=>a.action.endsWith("paper-apply")).length,0);
  await click(ui,"确认保存新稿");
  assert.match(ui.box.textContent,/已保存.*v2/);
  const write=ui.calls.find(a=>a.action.endsWith("paper-apply"));
  assert.deepEqual(write,{...scope7,action:"workflow-recompute-paper-apply",chat:"chat",versionId,
     kind:"typ",rev:1,reviewId,names:["chart.svg"],pdfSha256});
  assert.ok(!ui.action("确认保存新稿"));
});

test("reviewed PDFs stay available from historical versions after recompilation",async t=>{
  const reviewed={kind:"typ",rev:2,sha256:pdfSha256};
  const ui=await runUI(t,args=>args.action.endsWith("-versions")?
    {...scope7,versions:[{...version,reviewed:[reviewed]}],more:false}:
    {versionId,sha256:pdfSha256,base64:previewPDF,reviewed},
    {topology:{...returned,lastVersion:version},writable:false});
  await click(ui,"成果版本");
  await click(ui,"下载审阅稿 Typst v2");
  await tick(25);
  assert.deepEqual(ui.calls.at(-1).reviewed,reviewed);
  assert.equal(await ui.files[0].blob.text(),atob(previewPDF));
});

test("paper preview can reach the final page when the embedded viewer is unavailable",async t=>{
  const release=releaseAPI({adopted:true});
  const ui=await publishing(t,args=>args.action==="render-pdf-pages"?
    {ok:true,pageCount:2,pages:[pngData]}:release(args));
  await ready8(ui,"编译整篇预览");
  await click(ui,"编译整篇预览");
  await ready8(ui,"按页查看");
  await click(ui,"按页查看");
  await click(ui,"下一页");
  assert.match(ui.box.textContent,/第 2 页，共 2 页/);
  assert.equal(ui.calls.at(-1).firstPage,2);
  assert.equal(ui.calls.at(-1).pdfBase64,previewPDF);
  assert.equal(ui.calls.at(-1).maxPages,1);
  assert.equal(ui.box.all().filter(n=>n.tagName==="IMG").length,1);
  assert.ok(ui.action("确认保存新稿"));
});

test("a full download queue keeps the verified preview available and reports the failure",async t=>{
  const ui=await runUI(t,releaseAPI({adopted:true}),{topology:{...returned,lastVersion:version},acceptDownload:false});
  await click(ui,"成果版本");await click(ui,"图件与论文");
  await ready8(ui,"编译整篇预览");await click(ui,"编译整篇预览");
  await ready8(ui,"下载预览 PDF");await click(ui,"下载预览 PDF");
  assert.match(ui.box.textContent,/预览稿未加入下载队列/);
  assert.ok(ui.action("确认保存新稿"));
});

const line9={file:"supp.typ",line:12,column:9,where:"caption",metric:"slope",literal:"2.00",before:"2",after:"3",
  figureId:attachment,path:"means.csv",ambiguous:true};
const claims9={hits:[line9],count:1,files:["main.typ","supp.typ"],partial:false,truncated:false};
test("a stale or inconsistent numeric preview cannot be acknowledged",async t=>{
  for (const change of [{resultId:attachment},{archiveSha256:rev},{claims:null},
      {updates:[{...preview8.updates[0],dataSha256:sha}]},
      {claims:{...claims9,hits:[{...line9,after:"99"}]}},
      {claims:{...claims9,hits:[{...line9,file:"absent.typ"}]}}]) {
    const ui=await publishing(t,releaseAPI({adopted:true,preview:{...preview8,...change}}));
    await ready8(ui,"编译整篇预览");await click(ui,"编译整篇预览");
    await tick(20);
    assert.match(ui.box.textContent,/预览内容与所选版本不符/);
    assert.ok(!ui.action("确认保存新稿"));
  }
});

test("paper claims require explicit review and expose positions without rewriting source",async t=>{
  const ui=await publishing(t,releaseAPI({adopted:true,preview:{...preview8,claims:claims9}}));
  await ready8(ui,"编译整篇预览");await click(ui,"编译整篇预览");await ready8(ui,"确认保存新稿");
  assert.match(ui.box.textContent,/supp.typ.*第 12 行.*图注/);
  assert.match(ui.box.textContent,/斜率.*2.00.*3/);
  assert.match(ui.box.textContent,/来源不唯一/);
  assert.ok(ui.action("确认保存新稿").disabled);
  await click(ui,"已核对数值与来源");
  await click(ui,"确认保存新稿");
  assert.equal(ui.calls.find(c=>c.action.endsWith("-paper-apply")).claimsChecked,true);
});

test("source binding is optional, exclusive per location and invalidates an earlier acknowledgement",async t=>{
  const ui=await publishing(t,releaseAPI({adopted:true,preview:{...preview8,claims:claims9}}));
  await ready8(ui,"编译整篇预览");await click(ui,"编译整篇预览");await ready8(ui,"确认保存新稿");
  await click(ui,"已核对数值与来源");await click(ui,"关联此来源");
  assert.ok(ui.action("确认保存新稿").disabled);
  await click(ui,"已核对数值与来源");await click(ui,"确认保存新稿");
  assert.deepEqual(ui.calls.find(c=>c.action.endsWith("-paper-apply")).claimBindings,[0]);
});

test("incomplete numeric screening cannot imply no matches or bypass review",async t=>{
  const claims={...claims9,hits:[],count:0,partial:true};
  const ui=await publishing(t,releaseAPI({adopted:true,preview:{...preview8,claims}}));
  await ready8(ui,"编译整篇预览");await click(ui,"编译整篇预览");await ready8(ui,"确认保存新稿");
  assert.match(ui.box.textContent,/未完整核对/);
  assert.ok(ui.action("确认保存新稿").disabled);
  await click(ui,"放弃预览");await click(ui,"编译整篇预览");
  await ready8(ui,"确认保存新稿");assert.ok(ui.action("确认保存新稿").disabled);
});

test("result history shows the reviewed data, plot revision and paper without loading any PDF",async t=>{
  const charts=[{original:attachment,id:issuedId,version:issuedVersion,sha256:chart8.newSha256}];
  const papers=[{kind:"typ",rev:2,resultId,archiveSha256:sha,claimCount:1,checked:true,sha256:pdfSha256,
    figures:[{id:issuedId,version:issuedVersion,target:"panel.svg",path:"means.csv",sha256:rev}]}];
  const ui=await runUI(t,()=>({...scope7,versions:[{...version,charts,papers}],more:false}),
    {topology:{...returned,lastVersion:version},writable:false});
  await click(ui,"成果版本");
  assert.match(ui.box.textContent,/成果来源.*Typst v2.*panel.svg/);
  assert.match(ui.box.textContent,/已核对 1 条/);
  assert.ok(ui.box.textContent.includes('对比包 '+sha.slice(0,12)));
  assert.equal(ui.calls.filter(a=>a.action.endsWith("-backup")).length,0);
});

test("damaged lineage disables that PDF while the file backup remains available",async t=>{
  const papers=[{kind:"typ",rev:2,resultId:attachment,archiveSha256:sha,sha256:pdfSha256,figures:[]}];
  const reviewed=[{kind:"typ",rev:2,sha256:pdfSha256}];
  const ui=await runUI(t,()=>({...scope7,versions:[{...version,papers,reviewed}],more:false}),
    {topology:{...returned,lastVersion:version},writable:false});
  await click(ui,"成果版本");
  assert.match(ui.box.textContent,/来源记录异常/);
  assert.ok(!ui.action("下载审阅稿 Typst v2"));
  assert.ok(ui.action("下载原件备份"));
});

test("wrong PDF and wrong source scope never give permission to save",async t=>{
  for(const patch of [{pdfSha256:rev},{versionId:issuedId},{names:["wrong.svg"]}]){
    const ui=await publishing(t,releaseAPI({adopted:true,preview:{...preview8,...patch}}));
    await ready8(ui,"编译整篇预览");
    await click(ui,"编译整篇预览");await tick(25);
    assert.ok(!ui.action("确认保存新稿"));
    assert.equal(ui.box.all().filter(n=>n.tagName==="OBJECT").length,0);
  }
});

test("semantic inspection binds the visible archive and table before asking for a key",async t=>{
  const ui=await runUI(t,args=>args.action.endsWith("semantic")?
    {...scope7,resultId,table:{...result.outputs[0],status:"fields",keys:null,columns:["x","y"],addedColumns:[],removedColumns:[]}}:
    {result},{topology:returned,writable:false});
  await click(ui,reopen);
  await click(ui,"按样本对齐");
  assert.deepEqual(ui.calls.at(-1),{...scope7,action:"workflow-recompute-semantic",chat:"chat",resultId,path:"means.csv",keys:null});
  assert.ok(ui.action("核对样本差异"));
  assert.ok(!ui.action("预览采用"));
});

test("read-only semantic progress and cancellation target exactly one request and allow a fresh retry",async t=>{
  const delayed=Promise.withResolvers(),cancelId="c".repeat(32),ids=[];
  const scope={...scope7,path:"means.csv",resultId};
  const header={...result.outputs[0],columns:["x","y"],addedColumns:[],removedColumns:[]};
  const ui=await runUI(t,args=>{
    if(args.action.endsWith("-semantic-control")){
      return {...scope,requestId:args.requestId,progress:{stage:"matching",rows:2048,cancelId,stopping:!!args.cancelId}};
    }
    if(!args.action.endsWith("-semantic"))return {result};
    if(!args.keys)return {...scope,table:{...header,status:"fields",keys:null,canTrack:true}};
    ids.push(args.requestId);
    if(ids.length===1)return delayed.promise;
    return {...scope,requestId:args.requestId,table:{...header,status:"compared",keys:args.keys,
      beforeRows:4,afterRows:4,matchedRows:4,movedRows:0,changedRows:0,changedCells:0,comparedColumns:1,
      addedRows:0,removedRows:0,added:[],removed:[],changes:[],truncated:false}};
  },{topology:returned,writable:false});
  await click(ui,reopen);await click(ui,"按样本对齐");
  ui.find("aria-label","样本 ID").fire("click");await settle();
  ui.find("data-option-value","x").fire("click");await settle();
  await click(ui,"核对样本差异");
  assert.match(ids[0],/^[a-f0-9]{32}$/);
  for(let i=0;i<100&&!ui.action("取消核对");i++)await tick(15);
  assert.match(ui.box.textContent,/新表.*2,048/);
  assert.ok(!ui.action("暂停核对"));
  await click(ui,"取消核对");
  assert.deepEqual(ui.calls.at(-1),{...scope,action:"workflow-recompute-semantic-control",chat:"chat",requestId:ids[0],cancelId});
  assert.match(ui.box.textContent,/正在取消/);
  delayed.resolve({ok:false,message:"已取消样本核对"});await settle();
  assert.match(ui.box.textContent,/已取消样本核对/);
  assert.ok(!ui.find("aria-label","样本差异结果"));
  await click(ui,"核对样本差异");
  assert.notEqual(ids[0],ids[1]);
  assert.match(ui.box.textContent,/匹配 4/);
});

test("pause waits for the server and resume uses a new request with the original indexing mode",async t=>{
  const delayed=Promise.withResolvers(),cancelId="b".repeat(32);
  const scope={...scope7,path:"means.csv",resultId};
  const header={...result.outputs[0],columns:["x","y"],addedColumns:[],removedColumns:[],canTrack:true,keys:null};
  const point={id:"c".repeat(32),stage:"matching",rows:2048,keys:{id:"x"},temporaryIndex:true};
  let checkpoint;
  const ui=await runUI(t,args=>{
    if(args.action.endsWith("-semantic-control"))return {...scope,requestId:args.requestId,
      progress:{stage:"matching",rows:1024,cancelId,stopping:false,canPause:true,pausing:!!args.pauseId}};
    if(!args.action.endsWith("-semantic"))return {result};
    if(args.discardId)checkpoint=undefined;
    if(!args.keys)return {...scope,table:{...header,status:"fields",checkpoint}};
    if(!args.resumeId)return delayed.promise;
    return {...scope,requestId:args.requestId,table:{...header,status:"compared",indexMode:"temporary",keys:point.keys,
      beforeRows:2048,afterRows:2048,matchedRows:2048,movedRows:0,changedRows:0,changedCells:0,comparedColumns:1,
      addedRows:0,removedRows:0,added:[],removed:[],changes:[],truncated:false}};
  },{topology:returned,writable:false});
  await click(ui,reopen);await click(ui,"按样本对齐");
  ui.find("aria-label","样本 ID").fire("click");await settle();
  ui.find("data-option-value","x").fire("click");await settle();
  await click(ui,"使用临时索引");await click(ui,"核对样本差异");
  const requestId=ui.calls.at(-1).requestId;
  for(let i=0;i<100&&!ui.action("暂停核对");i++)await tick(15);
  await click(ui,"暂停核对");
  assert.deepEqual(ui.calls.at(-1),{...scope,action:"workflow-recompute-semantic-control",chat:"chat",requestId,pauseId:cancelId});
  assert.match(ui.box.textContent,/正在暂停/);
  assert.ok(!ui.action("继续核对") && !ui.action("取消核对"));
  checkpoint=point;
  delayed.resolve({...scope,requestId,table:{...header,status:"paused",checkpoint}});await settle();
  assert.match(ui.box.textContent,/新表.*2,048/);
  assert.ok(!ui.find("aria-label","样本差异结果"));
  await click(ui,"关闭对齐");await click(ui,"按样本对齐");
  assert.match(ui.box.textContent,/临时索引/);
  await click(ui,"继续核对");
  const fresh=ui.calls.at(-1).requestId;
  assert.match(fresh,/^[a-f0-9]{32}$/);
  assert.notEqual(fresh,requestId);
  const action="workflow-recompute-semantic";
  assert.deepEqual(ui.calls.at(-1),{...scope,chat:"chat",action,requestId:fresh,keys:point.keys,temporaryIndex:true,resumeId:point.id});
  assert.match(ui.box.textContent,/匹配 2,048/);
  assert.ok(!ui.action("继续核对"));
  checkpoint={...point,id:"e".repeat(32)};
  await click(ui,"关闭对齐");await click(ui,"按样本对齐");await click(ui,"放弃进度");
  assert.deepEqual(ui.calls.at(-1),{...scope,chat:"chat",action,keys:null,discardId:"e".repeat(32)});
  assert.ok(ui.action("核对样本差异") && !ui.action("继续核对"));
});

const localScope={...scope7,path:"means.csv",resultId};
const localPoint={id:"c".repeat(32),stage:"matching",rows:2048,keys:{id:"x"},temporaryIndex:true,savable:true};
const localHeader={...result.outputs[0],columns:["x","y"],addedColumns:[],removedColumns:[],canTrack:true,
  status:"fields",keys:null,canSaveCheckpoint:true};

test("a historical source is read-only even when the current workflow is writable and both records exist",async t=>{
  const slotId="e".repeat(32),past=pastAPI();
  const ui=await runUI(t,args=>args.action.endsWith("-semantic")?
    {...localScope,resultId:older.sourceId,table:{...localHeader,slotId,checkpoint:localPoint,
      recovery:{...localPoint,id:slotId,remainingMs:8000}}}:past(args),{topology:returned});
  await click(ui,"成果版本");await click(ui,"查看来源对比");await click(ui,"按样本对齐");
  assert.ok(ui.action("继续核对"));
  for(const label of ["保存本地进度","替换本地记录","清除本地记录","从本地恢复"])assert.ok(!ui.action(label),label);
});

test("local save, replacement and removal each bind a fresh human confirmation to the visible slot",async t=>{
  let slotId;
  const writes=[],ui=await runUI(t,args=>{
    if(args.action.endsWith("-semantic-checkpoint")){
      writes.push(args);
      slotId=args.intent==="forget"?null:String(writes.length).repeat(32);
      return {...localScope,savedId:slotId};
    }
    if(args.action.endsWith("-semantic"))return {...localScope,table:{...localHeader,checkpoint:localPoint,slotId}};
    return {result};
  },{topology:returned});
  await click(ui,reopen);await click(ui,"按样本对齐");
  await click(ui,"保存本地进度");
  assert.match(ui.box.textContent,/行号映射.*列序号.*校验.*工程备份/);
  assert.match(ui.box.textContent,/每.*账户.*工程.*1 份.*24 小时.*不自动删除/);
  await click(ui,"取消操作");
  assert.equal(writes.length,0);
  const common={...localScope,chat:"chat",action:"workflow-recompute-semantic-checkpoint",confirmed:true};
  for(const [button,confirm,expectedId] of [["保存本地进度","确认保存",null],
      ["替换本地记录","确认替换","1".repeat(32)],["清除本地记录","确认清除","2".repeat(32)]]){
    const before=writes.length;
    await click(ui,button);
    assert.equal(writes.length,before);
    if(expectedId)assert.match(ui.box.textContent,/其他.*工作流/);
    await click(ui,confirm);
    const clear=button==="清除本地记录";
    assert.deepEqual(writes[before],{...common,intent:clear?"forget":"save",expectedId,checkpointId:clear?null:localPoint.id});
    assert.equal(ui.calls.at(-1).action,"workflow-recompute-semantic");
    assert.ok(ui.action("继续核对"));
    assert.ok(!ui.action("从本地恢复"));
  }
  assert.ok(ui.action("保存本地进度"));
});

test("read-only restart uses a new task id with the saved mapping and never sends a hot resume or a write",async t=>{
  const slotId="e".repeat(32);
  const ui=await runUI(t,args=>{
    if(!args.action.endsWith("-semantic"))return {result};
    if(!args.keys)return {...localScope,table:{...localHeader,slotId,recovery:{...localPoint,id:slotId,remainingMs:8000}}};
    return {...localScope,requestId:args.requestId,table:{...localHeader,status:"compared",indexMode:"temporary",keys:args.keys,
      beforeRows:2048,afterRows:2048,matchedRows:2048,movedRows:0,changedRows:0,changedCells:0,comparedColumns:1,
      addedRows:0,removedRows:0,added:[],removed:[],changes:[],truncated:false}};
  },{topology:returned,writable:false});
  await click(ui,reopen);await click(ui,"按样本对齐");
  assert.ok(!ui.action("清除本地记录") && !ui.action("保存本地进度"));
  assert.ok(ui.action("核对样本差异"));
  await click(ui,"从本地恢复");
  const {requestId}=ui.calls.at(-1);
  assert.match(requestId,/^[a-f0-9]{32}$/);
  assert.notEqual(requestId,slotId);
  assert.deepEqual(ui.calls.at(-1),{...localScope,chat:"chat",action:"workflow-recompute-semantic",keys:{id:"x"},
    temporaryIndex:true,restartId:slotId,requestId});
  assert.match(ui.box.textContent,/匹配 2,048/);
});

test("invalid checkpoint receipts allow only a fresh header read, never an automatic second write",async t=>{
  for(const bad of [{ok:false},{path:"other"},{workflowRevision:"other"},{resultId:"other"},{savedId:null},{}]){
    const ui=await runUI(t,args=>args.action.endsWith("-semantic-checkpoint")?
      {...localScope,savedId:"a".repeat(32),...bad}:args.action.endsWith("-semantic")?
      {...localScope,table:{...localHeader,checkpoint:localPoint}}:{result},{topology:returned});
    await click(ui,reopen);await click(ui,"按样本对齐");await click(ui,"保存本地进度");await click(ui,"确认保存");
    assert.ok(!ui.action("确认保存"));
    if(!Object.keys(bad).length)assert.match(ui.box.textContent,/本地记录状态待核实/);
    await click(ui,"刷新进度");
    assert.equal(ui.calls.filter(a=>a.action.endsWith("-semantic-checkpoint")).length,1);
  }
});

test("pending writes offer review of recovery, never an automatic retry",async t=>{
  const pending={...version,status:"pending"};
  const ui=await runUI(t,args=>args.action.endsWith("-versions")?
    {...scope7,versions:[pending],more:false}:{change:{...reviewed,sourceId:versionId,intent:"restore",recovery:true,
      files:[{...reviewed.files[0],beforeSha256:"b".repeat(64),afterSha256:rev}],updates:null}},
    {topology:{...returned,lastVersion:pending}});
  assert.match(ui.box.textContent,/中断/);
  assert.ok(!ui.action("重跑并标记后续步骤"));
  await click(ui,"成果版本");
  await click(ui,"预览恢复");
  assert.ok(ui.action("确认恢复原件"));
  assert.ok(!ui.action("重跑并标记后续步骤"));
  await click(ui,"取消");
  assert.equal(ui.calls.filter(x=>x.action==="workflow-recompute-change").length,0);
});
