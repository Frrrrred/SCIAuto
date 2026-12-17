import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{InlineWorkflowsPanel}]=await loadShell("../ui/dag-workflow.js");
const hash=c=>c.repeat(64),rev=hash("a"),leftId=hash("b"),rightId=hash("c");
const source={id:"study",workflowRevision:rev,chatId:"c",status:"complete",doneCount:1,totalCount:1};
const version=(id,label)=>({id,label,workflowId:"study",workflowRevision:rev,createdAt:"2026-12-17T15:11:05Z",
  status:"verified",reason:"",reusable:true,duplicateOf:null,nodeCount:1,outputCount:1});
const a=version(leftId,"基线实验"),b=version(rightId,"换种子");
const current={status:"verified",reason:"",reusable:true,changes:[],changedNodes:[]};
const changed={status:"changed",reason:"上游已有变更",reusable:false,changedNodes:["n"],changes:[
  {node:"n",role:"input",path:"输入 1.csv",status:"changed"},{node:"n",role:"output",path:"图/结果.csv",status:"missing"}]};
const node={id:"n",tool:"sciauto_run_python",inputs:{"输入 1.csv":rev},outputs:{"图/结果.csv":rightId},attempt:2,
  operationId:"op-7",codeSha256:leftId,argsSha256:rev,parameters:{seed:17},runtime:{version:"3.11.6",transport:"host"}};
const report={ok:true,item:a,current,nodes:[node],metrics:[{metric:"RMSE",unit:"px",value:"0.125"}]};
const reference={ok:true,versionId:leftId,reference:"来源 study @ "+leftId,outputs:[{path:"图/结果.csv",sha256:rightId}]};
const compare={ok:true,leftId,rightId,left:current,right:changed,duplicate:false,truncated:true,
  differences:[{node:"n",field:"parameters.seed",before:17,after:18},{node:"n",field:"inputs.输入 1.csv",before:rev,after:rightId}],
  metrics:[{metric:"RMSE",unit:"px",before:"0.1",after:"0.10000000000000001",delta:"0.00000000000000001",reason:""},
    {metric:"PSNR",unit:"dB",before:null,after:"6",delta:null,reason:"缺少可比指标"}]};
const list=(items=[a,b],offset=0,total=items.length)=>({ok:true,items,offset,total,limit:20});
const fork=({versionId,intent})=>({ok:true,versionId,intent,workflowId:"wf_"+intent,workflowRevision:rightId,
  status:"ready",replayed:false});
const settle=async()=>{await tick();await tick();};

function testClipboard(t) {
  const previous=Object.getOwnPropertyDescriptor(globalThis,"navigator");
  const clipboard={writeText:async()=>{throw Error("denied");}};
  Object.defineProperty(globalThis,"navigator",{value:{clipboard},configurable:true});
  t.after(()=>{
    if (previous) Object.defineProperty(globalThis,"navigator",previous);
    else delete globalThis.navigator;
  });
  return clipboard;
}

async function screen(t,respond=()=>undefined,options={}) {
  const ui=mount(t),calls=[],ops=[],graphDraft={};
  const request=async(name,{project,op,args})=>{
    assert.equal(name,"lab-resources");
    assert.equal(op,"r18-front");
    ops.push(args.action);
    if(args.action==="workflows-list")return {workflows:options.workflows ?? [source]};
    if(args.action==="workflow-topology")return {workflowId:args.workflowId,workflowRevision:options.revision||rev,
      status:"complete",nodes:[],edges:[]};
    const kind=args.action.replace("workflow-experiment-","");
    calls.push({kind,project,...args});
    const result=await respond(kind,args);
    if(result!==undefined)return result;
    return {list:list(),check:report,compare,reuse:reference}[kind];
  };
  const draw=async(extra={})=>{
    ui.root.render(h(InlineWorkflowsPanel,{request,project:{id:"p",role:"owner",generation:2},session:{id:"c"},
      writable:true,graphDraft,showBuilder:true,...extra}));
    await settle();
  };
  await draw(options.props);
  const action=key=>ui.find("data-experiment-action",key);
  const click=async key=>{
    const el=action(key);
    assert.ok(el && !el.disabled,"action enabled: "+key);
    el.fire("click");await settle();
  };
  return {...ui,calls,ops,draw,action,click,field:name=>ui.find("aria-label",name)};
}

test("the conversation entry reads nothing until expanded and retains drafts on collapse",async t=>{
  const v=await screen(t,()=>undefined,{props:{showBuilder:false}});
  assert.deepEqual(v.calls,[]);
  await v.click("open");
  assert.deepEqual(v.calls,[{kind:"list",project:"p",action:"workflow-experiment-list",chat:"c",offset:0}]);
  const field=v.field("实验版本说明");
  field.value="本次尝试";field.fire("input");
  await settle();
  await v.click("verify");
  assert.match(v.box.textContent,/输入 1.csv/);
  await v.click("close");
  assert.ok(!v.find("data-experiment-history","true"));
  await v.click("open");
  assert.equal(v.field("实验版本说明").value,"本次尝试");
  assert.equal(v.calls.filter(c=>c.kind==="check").length,1);
  assert.ok(!v.action("reuse") || v.action("reuse").disabled);
});

test("an empty history records only the current topology, then distinguishes an existing record",async t=>{
  let saved=false;
  const v=await screen(t,kind=>{
    if(kind==="list")return list(saved?[a]:[]);
    if(kind==="record"){saved=true;return {ok:true,item:a,existing:true};}
  });
  await v.click("open");
  assert.match(v.box.textContent,/暂无实验版本/);
  const label=v.field("实验版本说明");
  label.value="  基线实验  ";label.fire("input");await settle();
  const record=v.action("record");
  record.fire("click");record.fire("click");await settle();
  assert.deepEqual(v.calls.filter(c=>c.kind==="record"),[{kind:"record",project:"p",action:"workflow-experiment-record",
    chat:"c",workflowId:"study",workflowRevision:rev,label:"基线实验"}]);
  assert.match(v.box.textContent,/已有记录/);
  assert.ok(v.action("verify"));
  assert.ok(!v.action("create") || v.action("create").disabled);
});

test("comparison keeps exact deltas, missing metrics and changed inputs distinct from frozen versions",async t=>{
  const v=await screen(t);
  await v.click("open");
  await v.click("compare");
  const panel=v.find("data-experiment-history","true");
  assert.deepEqual(v.calls.at(-1),{kind:"compare",project:"p",chat:"c",action:"workflow-experiment-compare",leftId,rightId});
  assert.match(panel.textContent,/seed.*17.*18/);
  assert.match(panel.textContent,/0\.00000000000000001/);
  assert.match(panel.textContent,/缺少可比指标/);
  assert.match(panel.textContent,/上游已有变更/);
  assert.match(panel.textContent,/仅显示部分/);
  assert.match(panel.textContent,/基准当前核对通过/);
  assert.match(v.box.textContent,/当前流程图仅有历史完成记录，尚未核实当前文件与执行回执/);
  assert.ok(!v.action("reuse") || v.action("reuse").disabled);
});

test("comparison leads with precise metrics and warns of changes before collapsed SHA-256 details",async t=>{
  const path="输入/中文 目录."+("long_file_".repeat(16))+"图像.mrc";
  const differences=[
    {node:"n",field:"inputs."+path,before:leftId,after:rightId},
    {node:"n",field:"outputs.结果.json",before:null,after:rev},
    {node:"n",field:"runtime.launcherPathSha256",before:rightId,after:null},
    {node:"n",field:"codeSha256",before:rev,after:rightId},
    {node:"n",field:"argsSha256",before:leftId,after:rev},
    {node:"n",field:"parameters.seed",before:17,after:18},
  ];
  const v=await screen(t,kind=>kind==="compare"?{...compare,differences}:undefined);
  await v.click("open");await v.click("compare");
  const panel=v.find("data-experiment-comparison","true");
  const details=panel.all().find(n=>n.tagName==="DETAILS");
  assert.ok(details && !("open" in details.attrs),"full digests use a closed native disclosure");
  const summary=details.firstChild;
  assert.equal(summary.tagName,"SUMMARY");
  assert.match(summary.textContent,/SHA-256.*5 项/);
  const compact=panel.childNodes.filter(n=>n!==details).map(n=>n.textContent).join("")+summary.textContent;
  assert.doesNotMatch(compact,/[a-f0-9]{64}/);
  assert.match(compact,/RMSE.*0\.00000000000000001.*缺少可比指标.*seed.*17.*18/);
  assert.match(compact,/上游已有变更.*输入 1.csv.*缺失/);
  assert.match(compact,/仅显示部分/);
  assert.ok(details.textContent.includes(path));
  assert.match(details.textContent,/结果.json.*launcherPathSha256.*代码摘要.*参数摘要/);
  const hashes=details.all().filter(n=>n.attrs["data-experiment-digest"]==="true");
  assert.deepEqual(hashes.map(n=>n.textContent),[leftId,rightId,rev,rightId,rev,rightId,leftId,rev]);
  assert.equal(details.all().filter(n=>n.tagName==="BUTTON").length,hashes.length);
});

test("copying a comparison digest preserves every digit and keeps a manual fallback without a new RPC",async t=>{
  const before="a".repeat(63)+"0",after="a".repeat(63)+"1";
  const differences=[{node:"eval",field:"inputs.对照 1.csv",before,after}];
  const v=await screen(t,kind=>kind==="compare"?{...compare,differences}:undefined);
  await v.click("open");await v.click("compare");
  const details=v.find("data-experiment-digests","true");
  assert.ok(details);
  const clipboard=testClipboard(t);
  const buttons=details.all().filter(n=>n.tagName==="BUTTON");
  assert.equal(buttons.length,2);
  assert.match(buttons[0].attrs["aria-label"],/基准.*eval.*对照 1.csv/);
  assert.match(buttons[1].attrs["aria-label"],/对照.*eval.*对照 1.csv/);
  buttons[0].fire("click");await settle();
  assert.match(details.textContent,/Ctrl\+C/);
  assert.ok(details.textContent.includes(before));
  const copied=[];
  clipboard.writeText=async value=>copied.push(value);
  for(const button of buttons){button.fire("click");await settle();}
  assert.deepEqual(copied,[before,after]);
  const notices=details.all().filter(n=>n.attrs.role==="status");
  assert.deepEqual(notices.map(n=>n.textContent),["已复制对照摘要。"]);
  assert.deepEqual(v.calls.map(c=>c.kind),["list","compare"]);
  await v.click("verify");
  assert.ok(!v.action("copy-hash"));
});

test("empty metrics, ordinary parameters and incomplete hashes do not create empty disclosures",async t=>{
  const differences=[{node:"n",field:"parameters.shuffle",before:true,after:false},
    {node:"n",field:"runtime.version",before:"3.12.14",after:"3.13.17"},
    {node:"n",field:"argsSha256",before:"bad",after:null}];
  const v=await screen(t,kind=>kind==="compare"?{...compare,metrics:[],differences}:undefined);
  await v.click("open");await v.click("compare");
  const panel=v.find("data-experiment-comparison","true");
  assert.match(panel.textContent,/暂无.*指标/);
  assert.match(panel.textContent,/shuffle.*true.*false.*3\.12\.14.*3\.13\.17.*bad/);
  assert.ok(!panel.all().some(n=>n.tagName==="DETAILS" || n.tagName==="BUTTON"));
});

test("rechecking before reuse shows the actual scope and loses stale references on invalidation",async t=>{
  let status=current;
  const v=await screen(t,kind=>kind==="check"?{...report,current:status}:undefined);
  await v.click("open");
  assert.ok(!v.action("reuse") || v.action("reuse").disabled);
  await v.click("verify");
  for(const text of ["种子","3.11.6","op-7","0.125","图/结果.csv",leftId]) assert.ok(v.box.textContent.includes(text),text);
  await v.click("reuse");
  assert.equal(v.find("data-experiment-reference","true").value,reference.reference);
  assert.ok(v.action("copy"));
  status=changed;
  await v.click("verify");
  assert.match(v.box.textContent,/上游已有变更/);
  assert.match(v.box.textContent,/缺失/);
  assert.ok(!v.find("data-experiment-reference","true"));
  for(const key of ["reuse","create"])assert.ok(!v.action(key) || v.action(key).disabled);
});

test("read-only and changed roles cannot carry forward approval or old responses",async t=>{
  const old=Promise.withResolvers();
  const v=await screen(t,kind=>kind==="check"?old.promise:undefined);
  await v.click("open");
  await v.click("verify");
  assert.match(v.box.textContent,/正在核对/);
  const record=v.action("record")._sciautoProps.onClick;
  await v.draw({project:{id:"p",role:"reader",generation:3},writable:false});
  old.resolve(report);await settle();
  if(v.action("open"))await v.click("open");
  assert.match(v.box.textContent,/只读/);
  assert.ok(!v.action("record") || v.action("record").disabled);
  record();await settle();
  assert.ok(!v.calls.some(c=>c.kind==="record"));
  assert.ok(!v.box.textContent.includes("op-7"));
  await v.click("verify");
  await v.click("reuse");
  assert.ok(v.find("data-experiment-reference","true"));
  assert.ok(!v.action("create") || v.action("create").disabled);
});

test("a changed session generation invalidates choices, labels, references, intents and delayed callbacks",async t=>{
  const pending=Promise.withResolvers();
  let reads=0;
  const scope=generation=>({project:{id:"p",role:"owner"},session:{id:"c",toolEventStream:{generation}}});
  const v=await screen(t,kind=>{
    if(kind==="fork")throw Error("接收中断");
    if(kind==="check" && ++reads===3)return pending.promise;
  },{props:scope(11)});
  await v.click("open");
  const field=v.field("实验版本说明");
  field.value="不可跨代";field.fire("input");await settle();
  await v.click("verify");await v.click("create");
  await v.click("verify");await v.click("reuse");
  assert.ok(v.find("data-experiment-reference","true"));
  const stale=v.action("create")._sciautoProps.onClick;
  await v.draw(scope(12));
  assert.ok(!v.find("data-experiment-reference","true"));
  stale();await settle();
  if(v.action("open"))await v.click("open");
  assert.equal(v.field("实验版本说明").value,"");
  await v.click("verify");
  await v.draw(scope(13));
  pending.resolve(report);await settle();
  assert.ok(!v.find("data-experiment-check","verified"));
  if(v.action("open"))await v.click("open");
  await v.click("verify");await v.click("create");
  const intents=v.calls.filter(c=>c.kind==="fork").map(c=>c.intent);
  assert.equal(intents.length,2);
  assert.notEqual(intents[0],intents[1]);
});

test("uncertain creation retries the same intent and never runs the new draft",async t=>{
  const options={workflows:[source]};
  let attempts=0;
  const v=await screen(t,(kind,args)=>{
    if(kind!=="fork")return;
    if(++attempts===1)throw Error("回执丢失");
    const receipt=fork(args);
    options.workflows=[source,{id:receipt.workflowId,workflowRevision:receipt.workflowRevision,status:"ready",chatId:"c"}];
    return {...receipt,replayed:true};
  },options);
  await v.click("open");
  await v.click("verify");
  await v.click("create");
  assert.match(v.box.textContent,/回执丢失/);
  await v.click("close");
  await v.click("open");
  await v.click("verify");
  await v.click("create");
  const sends=v.calls.filter(c=>c.kind==="fork");
  assert.equal(sends.length,2);
  assert.match(sends[0].intent,/^[0-9a-f]{32}$/);
  assert.equal(sends[0].intent,sends[1].intent);
  assert.equal(sends[1].versionId,leftId);
  assert.match(v.box.textContent,/待审.*未执行/);
  assert.ok(!v.ops.includes("workflow-node"));
  v.root.render(h("div"));await settle();
  await v.draw();
  assert.match(v.box.textContent,/待审.*未执行/,"返回工作流页仍定位到已核对的副本");
  options.workflows=[{...options.workflows[1],status:"complete",workflowRevision:hash("d")}];
  v.root.render(h("div"));await settle();
  await v.draw();
  assert.doesNotMatch(v.box.textContent,/待审.*未执行/,"不能把已运行的副本继续显示为未执行");
});

test("environment drift and invalid metrics remain readable without a false independent replication claim",async t=>{
  const drift={...changed,changes:[{node:"n",role:"environment",path:"",status:"changed"}]};
  const v=await screen(t,kind=>{
    if(kind==="list")return list([{...a,duplicateOf:rightId},b]);
    if(kind==="compare")return {...compare,duplicate:true};
    if(kind==="check")return {...report,current:drift,metrics:[{issue:"invalid",node:"n"},{issue:"limit"}]};
  });
  await v.click("open");
  assert.match(v.box.textContent,/相同配置候选.*不代表独立复现/);
  await v.click("compare");
  assert.match(v.find("data-experiment-comparison","true").textContent,/相同配置候选.*不代表独立复现/);
  assert.match(v.find("data-experiment-comparison","true").textContent,/旧配方指纹.*不含参数引用关系/);
  await v.click("verify");
  const panel=v.find("data-experiment-check","changed");
  assert.match(panel.textContent,/运行环境已变更/);
  assert.match(panel.textContent,/指标文件或回执无效/);
  assert.match(panel.textContent,/指标文件数量超限/);
  assert.ok(!v.action("reuse") && !v.action("create"));
});

test("a verified label alone cannot make an incomplete receipt reusable",async t=>{
  const broken=[{...report,nodes:[]},{...report,current:{...current,changedNodes:["n"]}},
    {...report,metrics:[null]},
    {...report,nodes:[{...node,outputs:{"图/结果.csv":"broken"}}]},
    {...report,item:{...a,status:"failed",reusable:false}},
    {...report,item:b},{...report,item:{...a,workflowRevision:rightId}}];
  const v=await screen(t,kind=>kind==="check"?broken.shift():undefined);
  await v.click("open");
  while(broken.length){
    await v.click("verify");
    assert.ok(v.find("role","alert"),"不完整的确认必须明确报错");
    assert.match(v.find("role","alert").textContent,/回执/);
    assert.doesNotMatch(v.box.textContent,/TypeError|Cannot read properties/);
    assert.ok(!v.action("reuse") && !v.action("create"));
  }
});

test("unavailable metrics do not invalidate verified file provenance, and copying has a manual fallback",async t=>{
  const metrics=[{issue:"invalid",node:"n"},{issue:"limit"}];
  const v=await screen(t,kind=>kind==="check"?{...report,metrics}:undefined);
  await v.click("open");await v.click("verify");
  const panel=v.find("data-experiment-check","verified");
  assert.match(panel.textContent,/n.*指标文件或回执无效/);
  assert.match(panel.textContent,/指标文件数量超限/);
  assert.ok(v.action("create"));
  await v.click("reuse");
  const ref=v.find("data-experiment-reference","true");
  let selected=false;
  ref.select=()=>{selected=true;};
  const clipboard=testClipboard(t);
  await v.click("copy");
  assert.ok(selected);
  assert.match(v.box.textContent,/Ctrl\+C/);
  assert.equal(ref.value,reference.reference);
  let copied;
  clipboard.writeText=async value=>{copied=value;};
  await v.click("copy");
  assert.equal(copied,reference.reference);
  assert.match(v.box.textContent,/已复制实验引用/);
});

test("a nonmatching comparison or changed output cannot carry a previous reference forward",async t=>{
  const v=await screen(t,kind=>{
    if(kind==="compare")return {...compare,rightId:leftId};
    if(kind==="reuse")return {...reference,outputs:[{path:"图/结果.csv",sha256:rev}]};
  });
  await v.click("open");
  await v.click("compare");
  assert.ok(!v.find("data-experiment-comparison","true"));
  assert.match(v.box.textContent,/回执/);
  await v.click("verify");
  await v.click("reuse");
  assert.ok(!v.find("data-experiment-reference","true"));
  assert.ok(!v.action("create"));
  assert.match(v.box.textContent,/回执/);
});

test("a missing or mismatched draft cannot select a different workflow or report creation",async t=>{
  const options={workflows:[source]};
  let seen=0;
  const v=await screen(t,(kind,args)=>{
    if(kind!=="fork")return;
    const receipt=fork(args);
    if(++seen===1)return {...receipt,intent:"a".repeat(32)};
    options.workflows=[source,{id:receipt.workflowId,workflowRevision:rev,status:"ready",chatId:"another"}];
    return receipt;
  },options);
  await v.click("open");
  await v.click("verify");
  await v.click("create");
  assert.match(v.box.textContent,/回执/);
  await v.click("verify");
  await v.click("create");
  assert.match(v.box.textContent,/尚未在清单中核实/);
  assert.doesNotMatch(v.box.textContent,/已新建待审/);
  assert.equal(v.ops.filter(op=>op==="workflow-topology").length,1);
  assert.equal(v.ops.filter(op=>op==="workflow-node").length,0);
});

test("stale graph, invalid record and failed list keep the editor safe",async t=>{
  const options={revision:rightId};
  let first=true;
  const v=await screen(t,kind=>{
    if(kind==="list" && first){first=false;throw Error("列表加载失败");}
    if(kind==="record")return {ok:true,item:{...a,workflowRevision:rightId},existing:false};
  },options);
  await v.click("open");
  assert.match(v.box.textContent,/列表加载失败/);
  assert.ok(v.action("record").disabled);
  await v.click("refresh");
  assert.ok(v.action("record").disabled);
  options.revision=rev;
  await v.draw({writable:false});
  await v.draw();
  if(v.action("open"))await v.click("open");
  const field=v.field("实验版本说明");
  field.value="应保留";field.fire("input");await settle();
  await v.click("record");
  assert.match(v.box.textContent,/回执/);
  assert.equal(v.field("实验版本说明").value,"应保留");
});

test("selecting across pages preserves the baseline, and closed reads cannot overwrite newer data",async t=>{
  const pending=Promise.withResolvers();
  const rows=Array.from({length:20},(_,i)=>version((100+i).toString(16).padStart(64,"0"),"版本"+i));
  let reads=0;
  const v=await screen(t,(kind,args)=>{
    if(kind==="list") {
      if(++reads===1)return pending.promise;
      return args.offset===0?list(rows,0,21):list([b],20,21);
    }
    if(kind==="compare")return {...compare,leftId:args.leftId,rightId:args.rightId};
  });
  await v.click("open");await v.click("close");await v.click("open");
  pending.resolve(list([a]));await settle();
  await v.click("next");
  const selector=v.field("实验对照版本");
  selector.fire("keydown",{key:"Enter"});await tick();
  selector.fire("keydown",{key:"Home"});await tick();
  selector.fire("keydown",{key:"Enter"});await settle();
  await v.click("compare");
  assert.equal(v.calls.at(-1).leftId,rows[0].id);
  assert.equal(v.calls.at(-1).rightId,rightId);
  await v.click("previous");
  assert.ok(!v.find("data-experiment-comparison","true"));
  assert.equal(v.calls.at(-1).offset,0);
});

const shared="图/结果.csv",imagePath="图/中文 空格/长标题"+"sample_".repeat(16)+".svg";
const verifiedNodes=[
  {...node,runtime:{...node.runtime,language:"python",timeoutSec:30,packageRevision:rev,
    launcherStamp:leftId,launcherPathSha256:rightId,environmentSha256:hash("d"),private:"NEVER SHOW"}},
  {...node,id:"figure",operationId:"op-8",inputs:{[shared]:rightId},outputs:{[imagePath]:leftId},runtime:{}},
  {...node,id:"review",operationId:"op-9",inputs:{},outputs:{},runtime:{}},
];
const steps=[
  {node:"n",state:"unchanged",parents:[]},
  {node:"figure",state:"unchanged",parents:[{node:"n",after:true,files:[shared]}]},
  {node:"review",state:"unchanged",parents:[{node:"figure",after:true,files:[]}]},
];
const figureId="a".repeat(32),figureVersion="b".repeat(32),savedVersion="c".repeat(32);
const links={
  partial:true,
  figures:[{id:figureId,version:figureVersion,node:"figure",role:"output",path:imagePath,affected:true}],
  manuscripts:[{kind:"typ",rev:5,attachments:[{id:figureId,version:savedVersion,ambiguous:true}]},
    {kind:"tex",rev:4,attachments:[{id:figureId,version:figureVersion,ambiguous:false}]}],
  claims:[{figureId,kind:"tex",rev:4,line:13,column:6,source:"PRIVATE.tex",text:"PRIVATE BODY"},
    {figureId,kind:"tex",rev:4,line:13,column:6,sourceIndex:1}],
};
const recorded={...a,nodeCount:3,outputCount:2};
const metric={...report.metrics[0],node:"n",sourceSha256:rightId,
  bindings:{sample:hash("1"),split:hash("2"),datasetSha256:rev,independentUnit:hash("3"),
    baseline:hash("4"),baselineVersion:hash("5"),uncertaintyRule:hash("6"),secret:"NEVER SHOW"}};
const lineage={format:"sciauto.experiment-lineage.v1",versionId:leftId,status:"verified",steps,links:null};
const checked={...report,item:recorded,nodes:verifiedNodes,metrics:[metric],lineage};
const drifted={...checked,current:{...changed,changedNodes:["n","figure","review"],changes:[changed.changes[0]]},
  lineage:{...lineage,status:"changed",steps:steps.map((s,i)=>({...s,state:i?"downstream":"direct"}))}};

async function checkedScreen(t,respond,options) {
  const v=await screen(t,(kind,args)=>{
    if(kind==="list")return list([recorded,b]);
    if(kind==="check")return respond(args);
    if(kind==="reuse")return {...reference,outputs:[...reference.outputs,{path:imagePath,sha256:leftId}]};
  },options);
  await v.click("open");
  await v.click("verify");
  return v;
}

test("evidence is collapsed, keeps exact bindings and runtime digests and performs no implicit lookups",async t=>{
  const v=await checkedScreen(t,()=>checked);
  const panel=v.find("data-experiment-lineage","verified");
  assert.equal(panel?.tagName,"DETAILS");
  assert.ok(!("open" in panel.attrs));
  assert.equal(panel.firstChild.tagName,"SUMMARY");
  assert.match(panel.firstChild.textContent,/证据与影响.*只读/);
  assert.doesNotMatch(panel.firstChild.textContent,/[a-f0-9]{64}/);
  assert.match(panel.textContent,/未发现变化/);
  assert.match(panel.textContent,/步骤依赖.*文件传递.*图\/结果.csv/);
  assert.match(panel.textContent,/历史指标.*数据泄漏.*独立复现/);
  assert.doesNotMatch(panel.textContent,/NEVER SHOW/);
  assert.equal(v.find("data-lineage-runtime","n").tagName,"DETAILS");
  assert.equal(v.find("data-lineage-metric","n").tagName,"DETAILS");
  for(const [key,value] of Object.entries({...metric.bindings,...verifiedNodes[0].runtime,sourceSha256:rightId}))
    if(/^[a-f0-9]{64}$/.test(value))assert.equal(v.find("data-lineage-hash",key).textContent,value);
  assert.deepEqual(v.calls.map(c=>c.kind),["list","check"]);
  assert.ok(!("includeLinks" in v.calls[1]));
  assert.ok(v.action("links") && !v.action("links").disabled);
  assert.equal(v.action("links").textContent,"核对基准版本关联成果");
  assert.ok(v.action("reuse"));
});

test("node focus follows both dependency types through the graph, and a changed input blocks reuse",async t=>{
  const byFile={...drifted,lineage:{...drifted.lineage,steps:drifted.lineage.steps.map(s=>
    s.node==="figure"?{...s,parents:[{...s.parents[0],after:false}]}:s)}};
  const v=await checkedScreen(t,()=>byFile);
  const panel=v.find("data-experiment-lineage","changed");
  assert.ok(panel);
  assert.match(v.find("data-lineage-node","n").textContent,/直接变化.*输入 1.csv/);
  assert.match(v.find("data-lineage-node","figure").textContent,/受上游影响.*文件传递/);
  assert.match(v.find("data-lineage-node","review").textContent,/受上游影响.*步骤依赖/);
  const focus=async id=>{
    v.find("data-lineage-focus",id).fire("click");await settle();
    return v.find("data-lineage-selection",id);
  };
  const root=await focus("n");
  assert.match(root.textContent,/上游.*无.*下游.*figure.*review.*受影响输出/);
  assert.ok(root.textContent.includes(shared) && root.textContent.includes(imagePath));
  const last=await focus("review");
  assert.match(last.textContent,/上游.*n.*figure.*下游.*无/);
  assert.ok(!await focus("review"));
  assert.deepEqual(v.calls.map(c=>c.kind),["list","check"]);
  assert.ok(!v.action("reuse") && !v.action("create"));
});

test("links require an explicit fresh check, distinguish historical attachments and report ambiguity and scope",async t=>{
  const v=await checkedScreen(t,args=>args.includeLinks?{...drifted,lineage:{...drifted.lineage,links}}:checked,
    {props:{project:{id:"p",role:"reader"},writable:false}});
  assert.ok(!v.find("data-lineage-links","partial"));
  await v.click("reuse");
  assert.ok(v.find("data-experiment-reference","true"));
  await v.click("links");
  assert.deepEqual(v.calls.at(-1),{kind:"check",project:"p",chat:"c",action:"workflow-experiment-check",
    versionId:leftId,includeLinks:true});
  assert.ok(!v.find("data-experiment-reference","true"));
  assert.ok(!v.action("reuse") && !v.action("create"));
  const panel=v.find("data-lineage-links","partial");
  assert.match(panel.textContent,/图件 1.*文稿 2.*论断 2/);
  assert.match(panel.textContent,/同会话.*候选.*人工复核/);
  assert.match(panel.textContent,/部分.*核/);
  assert.ok([figureId,figureVersion,savedVersion].every(value=>panel.textContent.includes(value)));
  assert.match(panel.textContent,/图件.*受影响.*Typst.*5.*歧义.*LaTeX/);
  assert.match(panel.textContent,/已绑定.*13.*6/);
  assert.match(panel.textContent,/子文件/);
  assert.match(panel.textContent,/序号仅用于区分本次核对的来源文件/);
  assert.match(panel.textContent,/来源文件 #1 · 第 13 行第 6 列/);
  assert.doesNotMatch(panel.textContent,/PRIVATE/);
  assert.ok(panel.textContent.includes(imagePath));
  await v.click("verify");
  assert.ok(!v.find("data-lineage-links","partial"));
});

test("expired evidence makes no dependency claims, and missing legacy lineage still works",async t=>{
  const missing={...checked,current:{...current,status:"unverified",reusable:false},
    lineage:{...lineage,status:"unverified",steps:steps.map(s=>({...s,state:"unknown",parents:[]}))}};
  const v=await checkedScreen(t,()=>missing);
  const panel=v.find("data-experiment-lineage","unverified");
  assert.match(panel.textContent,/未核实.*无法判断/);
  assert.doesNotMatch(panel.textContent,/未发现变化|受上游影响/);
  assert.ok(!v.action("links") && !v.action("reuse"));
  assert.ok(!v.find("data-lineage-focus","n"));
  const legacy=await screen(t);
  await legacy.click("open");await legacy.click("verify");
  assert.ok(legacy.action("reuse") && !legacy.action("links"));
});

test("invalid lineage cannot leave reusable evidence or publish cross-version and cyclic relationships",async t=>{
  const replace=(i,extra)=>({...lineage,steps:steps.map((s,n)=>n===i?{...s,...extra}:s)});
  const invalid=[null,{...lineage,format:"other"},{...lineage,versionId:rightId},{...lineage,status:"changed"},
    {...lineage,status:"unverified",steps:steps.map(s=>({...s,state:"unknown",parents:[]}))},
    {...lineage,steps:steps.slice(1)},replace(0,{node:"review"}),replace(0,{state:"direct"}),
    replace(0,{parents:[{node:"review",after:true,files:[]}]}),replace(1,{parents:[{node:"n",after:false,files:[]}]}),
    replace(1,{parents:[{node:"n",after:true,files:["other"]}]}),{...lineage,links}];
  const v=await checkedScreen(t,()=>({...checked,lineage:invalid.shift()}));
  for(;;){
    assert.ok(v.find("role","alert"));
    assert.ok(!v.action("reuse") && !v.action("links"));
    if(!invalid.length)break;
    await v.click("verify");
  }
});

test("empty links are scoped, invalid links are rejected and late results cannot cross a session",async t=>{
  const pending=Promise.withResolvers();
  const empty={partial:false,figures:[],manuscripts:[],claims:[]};
  let answer=empty;
  const v=await checkedScreen(t,async args=>args.includeLinks?{...checked,lineage:{...lineage,links:await answer}}:checked);
  await v.click("links");
  assert.match(v.find("data-lineage-links","complete").textContent,/图件 0.*文稿 0.*论断 0/);
  for(answer of [null,{...links,figures:[{...links.figures[0],path:"not-declared"}]},
    {...links,manuscripts:[{...links.manuscripts[0],kind:"other"}]},
    {...links,manuscripts:[links.manuscripts[0]]},
    {...links,figures:[{...links.figures[0],version:"wrong"}]},
    {...links,claims:[{...links.claims[0],line:0}]},
    {...links,claims:[{...links.claims[0],rev:3}]},
    {...links,claims:[{...links.claims[0],sourceIndex:0}]},
    {...links,claims:[{...links.claims[0],line:-1}]}]){
    await v.click("links");
    assert.ok(v.find("role","alert"));
    assert.ok(!v.action("reuse") && !v.find("data-lineage-links","partial"));
    await v.click("verify");
  }
  answer=pending.promise;
  await v.click("links");
  assert.ok(v.action("links").disabled && v.action("reuse").disabled);
  await v.draw({session:{id:"other"}});
  pending.resolve(links);await settle();
  assert.ok(!v.find("data-lineage-links","partial") && !v.action("links"));
});

test("file transfers preserve the declared input spelling while requiring the producer digest",async t=>{
  const spelling="图/结果.CSV";
  const edge={node:"n",after:false,files:[spelling]};
  const graph={...lineage,steps:steps.map(s=>s.node==="figure"?{...s,parents:[edge]}:s)};
  let value=rightId;
  const v=await checkedScreen(t,()=>({...checked,lineage:graph,
    nodes:verifiedNodes.map(n=>n.id==="figure"?{...n,inputs:{[spelling]:value}}:n)}));
  assert.ok(v.find("data-lineage-parent","n")?.textContent.includes(spelling));
  value=leftId;
  await v.click("verify");
  assert.ok(v.find("role","alert") && !v.action("reuse"));
});

test("dynamic argument references can bind a step without a file or after clause, and expose only the digest",async t=>{
  let referenceSha256=hash("9");
  const v=await checkedScreen(t,()=>{
    const steps=drifted.lineage.steps.map(s=>({...s,parents:s.parents.map(p=>({
      ...p,after:s.node!=="review",referenceSha256,expression:"PRIVATE CONTENT",
    }))}));
    return {...drifted,lineage:{...drifted.lineage,steps}};
  });
  const review=v.find("data-lineage-node","review");
  assert.match(review?.textContent,/受上游影响.*参数引用/);
  assert.doesNotMatch(review.textContent,/步骤依赖|文件传递|PRIVATE/);
  assert.match(v.find("data-lineage-node","figure").textContent,/步骤依赖.*文件传递.*参数引用/);
  assert.equal(v.find("data-lineage-hash","referenceSha256").textContent,referenceSha256);
  v.find("data-lineage-focus","n").fire("click");await settle();
  assert.match(v.find("data-lineage-selection","n").textContent,/下游.*review/);
  referenceSha256="9".repeat(63);
  await v.click("verify");
  assert.ok(v.find("role","alert") && !v.action("links"));
});

test("an inconsistent impact set or unbound historical measurement is not accepted",async t=>{
  const failures=[{...drifted,current:{...drifted.current,changedNodes:["n"]}},
    {...checked,metrics:[{...metric,sourceSha256:rev}]},
    {...checked,metrics:[{...metric,bindings:{...metric.bindings,datasetSha256:leftId}}]},
    {...checked,metrics:[{...metric,bindings:{...metric.bindings,sample:"missing"}}]}];
  const v=await checkedScreen(t,()=>failures.shift());
  for(;;){
    assert.ok(v.find("role","alert") && !v.action("links") && !v.action("reuse"));
    if(!failures.length)break;
    await v.click("verify");
  }
});

test("version impact stays separate from truncated changes and distinguishes unavailable dependencies",async t=>{
  let impact={status:"compared",before:[{node:"n",state:"direct"},{node:"review",state:"downstream"}],
    after:[{node:"new",state:"direct"}]};
  const v=await screen(t,kind=>kind==="compare"?{...compare,impact}:undefined);
  await v.click("open");await v.click("compare");
  const panel=v.find("data-experiment-impact","compared");
  assert.equal(panel?.tagName,"DETAILS");
  assert.ok(!("open" in panel.attrs));
  assert.match(panel.textContent,/版本变更影响.*潜在.*因果/);
  assert.match(v.find("data-impact-side","before").textContent,/基准.*n.*review/);
  assert.match(v.find("data-impact-side","after").textContent,/对照.*new/);
  impact={status:"unverified",before:[],after:[]};
  await v.click("compare");
  assert.match(v.find("data-experiment-impact","unverified").textContent,/依赖.*无法判断/);
  impact={status:"unverified",before:[{node:"n",state:"direct"}],after:[]};
  await v.click("compare");
  assert.ok(v.find("role","alert") && !v.find("data-experiment-comparison","true"));
});

test("a compared impact needs two currently checked graphs while legacy and unavailable comparisons remain readable",async t=>{
  const unavailable={...current,status:"unverified",reusable:false};
  let answer={...compare,left:unavailable};
  const v=await screen(t,kind=>kind==="compare"?answer:undefined);
  await v.click("open");await v.click("compare");
  assert.ok(v.find("data-experiment-comparison","true"));
  answer={...answer,impact:{status:"unverified",before:[],after:[]}};
  await v.click("compare");
  assert.ok(v.find("data-experiment-impact","unverified"));
  for(const side of ["left","right"]){
    answer={...compare,[side]:unavailable,impact:{status:"compared",before:[],after:[]}};
    await v.click("compare");
    assert.ok(v.find("role","alert") && !v.find("data-experiment-comparison","true"));
  }
});

test("a claim cannot bind when the same manuscript revision gives one figure mixed versions or ambiguous matches",async t=>{
  const doc=links.manuscripts[1],attachment=doc.attachments[0];
  let manuscripts=[{...doc,attachments:[attachment,{...attachment}]}];
  const v=await checkedScreen(t,args=>args.includeLinks?
    {...checked,lineage:{...lineage,links:{...links,manuscripts}}}:checked);
  await v.click("links");
  assert.ok(v.find("data-lineage-links","partial"),"two occurrences of the same known version are valid");
  for(manuscripts of [
    [{...doc,attachments:[attachment,{...attachment,version:savedVersion}]}],
    [{...doc,attachments:[attachment,{...attachment,ambiguous:true}]}],
    [doc,{...doc,attachments:[{...attachment,version:savedVersion}]}],
  ]){
    await v.click("links");
    assert.ok(v.find("role","alert") && !v.find("data-lineage-links","partial"));
    await v.click("verify");
  }
});
