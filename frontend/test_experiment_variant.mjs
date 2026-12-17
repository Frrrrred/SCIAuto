import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{InlineWorkflowsPanel}]=await loadShell("../ui/dag-workflow.js");
const digest=n=>n.repeat(64);
const identity={workflowId:"draft",workflowRevision:digest("a")};
const scope={...identity,versionId:digest("b")};
const source={versionId:scope.versionId,workflowId:"original",createdAt:"2026-12-17T11:00:00Z",match:"candidate"};
const page={ok:true,...identity,items:[source],offset:0,total:1,limit:20,scanned:1};
const python="sciauto_run_python",read="sciauto_read_file",path="实验 结果/variant_run.json";
const output={node:"evaluate",role:"compute",path,sha256:digest("c")};
const metric={node:"evaluate",metric:"accuracy",unit:"%",datasetSha256:digest("1"),sampleSha256:digest("2"),
  splitSha256:digest("3"),sourceSha256:output.sha256};
const assessment={...scope,ok:true,status:"eligible",reviewId:digest("4"),sourceWorkflowRevision:digest("5"),
  outputs:[output],metrics:[metric],cost:{computations:1,historicalMs:14},reasons:[]};
const graph={...identity,status:"ready",hasExperimentHistory:true,reuseSupported:true,edges:[],
  outputProtection:{blocked:true,paths:[path]},
  nodes:[{id:"load",tool:read,status:"ready"},{id:"evaluate",tool:python,status:"pending",after:["load"],requiresHumanApproval:true},
    {id:"verify",tool:read,status:"pending",after:["evaluate"]}]};
const parameters=["threshold","scale","flag"].map((name,i)=>({node:"evaluate",name,
  kind:["int","float","bool"][i],value:["3","1.0","false"][i]}));
const program={id:"evaluate",tool:python,inputs:["中文 数据/cases.json"],outputs:[path],
  code:"threshold = 3\nprint(threshold)\n",execution:{timeoutSec:30}};
const reader={id:"verify",tool:read,inputs:[path],outputs:[]};
const original={reviewId:"6".repeat(32),parameters,changes:[],nodes:[program,reader],kept:["load"],
  workflowId:source.workflowId,workflowRevision:assessment.sourceWorkflowRevision,verifiedOutputs:{[path]:output.sha256},
  protectedFiles:[path],bytes:100,largeReferences:["中文 数据/cases.json"]};
const changed={...original,reviewId:"7".repeat(32),changes:[{node:"evaluate",name:"threshold",before:"3",after:"2"}],
  nodes:[{...program,code:program.code.replace("3","2")},reader]};
const preview=plan=>({ok:true,...scope,plan,recent:[]});
const bytes=Buffer.from([80,75,3,4,12,41,56]);
const archiveSha256=createHash("sha256").update(bytes).digest("hex");
const result={id:"8".repeat(32),archiveSha256,changes:changed.changes,createdAt:"2026-12-17T12:00:00Z",
  outputs:[{path,beforeSha256:output.sha256,afterSha256:digest("d")}],
  metrics:[{path,node:"evaluate",metric:"accuracy",unit:"%",before:"75",after:"100",delta:"25"}],
  cost:{originalMs:14,variantMs:17}};
const file={...scope,ok:true,resultId:result.id,name:"variant-"+result.id+".zip",sha256:archiveSha256,base64:bytes.toString("base64")};
const settle=async()=>{await tick();await tick();};

async function fixture(t,options={}) {
  const v=mount(t),calls=[],downloads=[];
  const workflow={id:identity.workflowId,workflowRevision:identity.workflowRevision,chatId:"chat",status:"ready",
    totalCount:3,doneCount:0,pendingNodes:["load","evaluate","verify"]};
  const request=async (name,{project,op,args})=>{
    assert.deepEqual([name,project,op],["lab-resources","project","r18-front"]);
    calls.push(args);
    const {action}=args;
    if(action==="workflows-list")return {workflows:[workflow]};
    if(action==="workflow-topology")return {...graph,...options.graph};
    if(action==="workflow-experiment-candidates")return page;
    if(action==="workflow-experiment-assess")return options.assessment || assessment;
    const kind=action.replace("workflow-experiment-variant-","");
    const custom=options.reply?.(kind,args);
    if(custom!==undefined)return custom;
    if(kind==="preview")return preview(args.changes.evaluate?changed:original);
    if(kind==="run")return {ok:true,...scope,result:{...result,changes:args.changes.evaluate?changed.changes:[]}};
    if(kind==="result")return file;
    throw Error("unexpected command");
  };
  const draw=async extra=>{
    v.root.render(h(InlineWorkflowsPanel,{request,project:{id:"project",role:"owner"},session:{id:"chat"},
      writable:true,showBuilder:true,downloads:{enqueueExport(...args){downloads.push(args);return true;}},...extra}));
    await settle();
  };
  const button=id=>v.find("data-variant-action",id),reuse=id=>v.find("data-reuse-action",id);
  const click=async id=>{
    const target=button(id) || reuse(id);
    assert.ok(target && !target.disabled,"expected enabled "+id);
    target.fire("click");await settle();
  };
  const field=name=>v.find("data-variant-param","evaluate."+name);
  const edit=async (name,value)=>{
    const node=field(name);
    assert.ok(node && !node.disabled);
    node.value=value;node.fire("input");await settle();
  };
  const ordinary=()=>v.box.all().filter(el=>el.tagName==="BUTTON" && /运行就绪步骤|仅运行一批/.test(el.textContent));
  const writes=()=>calls.filter(c=>c.action==="workflow-node" || c.action.endsWith("-variant-run"));
  await draw(options.props);
  return {...v,button,reuse,draw,click,edit,field,calls,downloads,ordinary,writes,
    phase:id=>v.find("data-experiment-variant",id)};
}

async function open(t,options) {
  const v=await fixture(t,options);
  await v.click("assess");await v.click("open");
  return v;
}

test("historical files and unavailable checks block both ordinary dispatches without hiding candidate review",async t=>{
  for(const paths of [[path],[]]){
    const v=await fixture(t,{graph:{outputProtection:{blocked:true,paths}}});
    assert.equal(v.ordinary().length,2);
    for(const button of v.ordinary()){
      assert.ok(button.disabled);
      button._sciautoProps.onClick?.();await settle();
    }
    const warning=v.find("data-output-protection","blocked");
    assert.ok(warning);
    if(paths.length)assert.ok(warning.textContent.includes(path));
    else assert.match(warning.textContent,/无法|未能/);
    assert.deepEqual(v.writes(),[]);
    assert.ok(!v.button("open"));
    await v.click("assess");
    assert.ok(v.button("open") && v.reuse("cite"));
    assert.ok(!v.calls.some(c=>c.action.includes("-variant-")));
  }
  const v=await fixture(t,{graph:{outputProtection:undefined}});
  assert.ok(v.ordinary().every(el=>!el.disabled));
});

test("one explicit copy approval binds the complete preview and changed fields to the original version",async t=>{
  const v=await open(t);
  const request={action:"workflow-experiment-variant-preview",chat:"chat",...scope,changes:{}};
  assert.deepEqual(v.calls.at(-1),request);
  assert.equal(v.field("threshold").value,"3");
  assert.equal(v.find("data-variant-code","evaluate").textContent,program.code);
  assert.match(v.find("data-variant-node","evaluate").textContent,/本机.*30.*秒/);
  assert.match(v.find("data-variant-node","evaluate").textContent,/人工断点/);
  assert.match(v.phase("preview").textContent,/临时副本.*沙箱/);
  assert.ok(v.find("data-variant-protected",path));
  assert.match(v.phase("preview").textContent,/100.*字节/);
  assert.match(v.phase("preview").textContent,/大文件/);
  assert.match(v.find("data-variant-kept","true").textContent,/load/);
  const old=v.button("run")._sciautoProps.onClick;
  await v.edit("threshold","2");
  old();await settle();
  assert.ok(v.phase("edited") && !v.button("run"));
  assert.equal(v.calls.at(-1).changes.evaluate,undefined);
  assert.deepEqual(v.writes(),[]);
  await v.click("preview");
  const changes={evaluate:{threshold:"2"}};
  assert.deepEqual(v.calls.at(-1),{...request,changes});
  assert.match(v.find("data-variant-change","evaluate.threshold").textContent,/3.*2/);
  assert.equal(v.find("data-variant-code","evaluate").textContent,changed.nodes[0].code);
  const approve=v.button("run")._sciautoProps.onClick;
  approve();approve();await settle();
  assert.deepEqual(v.writes(),[{...request,action:"workflow-experiment-variant-run",changes,
    approval:{reviewId:changed.reviewId,nodes:["evaluate","verify"]}}]);
  assert.ok(v.phase("result") && !v.button("run"));
  assert.match(v.find("data-variant-metric","evaluate.accuracy").textContent,/75.*100.*25/);
  assert.ok(v.find("data-variant-metric","evaluate.accuracy").textContent.includes(path));
  assert.ok(v.find("data-variant-output",path));
  for(const key of ["beforeSha256","afterSha256","archiveSha256"])
    assert.equal(v.find("data-variant-hash",key).textContent,key==="archiveSha256"?archiveSha256:result.outputs[0][key]);
  assert.match(v.find("data-variant-cost","true").textContent,/14.*17/);
  assert.match(v.find("data-variant-cost","true").textContent,/Python.*合计.*墙钟/);
  assert.ok(!v.find("data-confirm-program","true"));
  assert.equal(v.downloads.length,0);
  await v.click("download");
  assert.deepEqual(v.calls.at(-1),{action:"workflow-experiment-variant-result",chat:"chat",...scope,resultId:result.id});
  assert.equal(v.downloads.length,1);
  const [name,blob,mime]=v.downloads[0];
  assert.deepEqual([name,mime],[file.name,"application/zip"]);
  assert.deepEqual(Buffer.from(await blob.arrayBuffer()),bytes);
});

test("typed edits ignore canonical equivalents, reject invalid numbers and keep server-normalised floats",async t=>{
  const plan={...changed,parameters:parameters.slice().reverse(),changes:[{node:"evaluate",name:"scale",before:"1.0",after:"2.0"},
    {node:"evaluate",name:"flag",before:"false",after:"true"}]};
  const v=await open(t,{reply:(kind,args)=>kind==="preview" && args.changes.evaluate?preview(plan):undefined});
  for(const bad of ["", "NaN", "1e500"," 5 ", "1.7"]){
    await v.edit("threshold",bad);
    assert.ok(v.phase("edited") && !v.button("run") && v.button("preview").disabled);
  }
  await v.edit("threshold","3");
  for (const bad of ["1.00000000000000001","1e-999","NaN","1e10000"]){
    await v.edit("scale",bad);
    assert.ok(v.button("preview").disabled);
  }
  await v.edit("scale","1");await v.edit("flag","true");
  await v.click("preview");
  assert.deepEqual(v.calls.at(-1).changes,{evaluate:{flag:"true"}});
  assert.ok(!v.button("run"));
  await v.edit("scale","2");await v.click("preview");
  assert.deepEqual(v.calls.at(-1).changes,{evaluate:{scale:"2",flag:"true"}});
  assert.ok(v.phase("preview") && v.button("run"));
  await v.edit("threshold","4");await v.click("preview");
  assert.deepEqual(v.calls.at(-1).changes,{evaluate:{threshold:"4",scale:"2.0",flag:"true"}});
  assert.ok(v.phase("edited") && !v.button("run"),"partial acceptance cannot authorize the other edits");
  assert.deepEqual(v.writes(),[]);
});

test("an unchanged independent rerun keeps the default parameters and marks missing scope and timing",async t=>{
  const v=await open(t,{reply:kind=>kind==="run"?{ok:true,...scope,result:{...result,changes:[],metrics:[],
    cost:{originalMs:null,variantMs:null}}}:undefined});
  await v.click("run");
  assert.deepEqual(v.writes()[0].changes,{});
  assert.match(v.phase("result").textContent,/无法比较|不可比/);
  assert.match(v.find("data-variant-cost","true").textContent,/未记录/);
  assert.ok(v.ordinary().every(el=>el.disabled));
});

test("invalid identities, code, nodes and protected files can never become an approval",async t=>{
  for(const reply of [{...preview(original),workflowRevision:digest("e")},{...preview(original),versionId:digest("f")},
    ...[{reviewId:"other"},{parameters:[...parameters,parameters[0]]},{parameters:[{...parameters[0],value:"2.1"}]},
      {workflowId:"wrong"},{workflowRevision:digest("1")},{verifiedOutputs:{[path]:digest("e")}},
      {nodes:[{...program,code:""},reader]},{nodes:[{...program,execution:null},reader]},
      {nodes:[{...program,execution:{timeoutSec:0}},reader]},
      {nodes:[{...program,environment:"sandbox"},reader]},
      {nodes:[{...program,execution:{transport:"project_rpc",timeoutSec:30}},reader]},
      {nodes:[{...program,id:"other"},reader]},{nodes:[{...program,tool:read},reader]},
      {kept:["verify"]},{protectedFiles:[]},{protectedFiles:["another"]},{changes:changed.changes},
      {bytes:-1},{nodes:[program,program]}].map(p=>preview({...original,...p}))]){
    const v=await open(t,{reply:()=>reply});
    assert.ok(v.phase("error") && !v.button("run"));
    assert.deepEqual(v.writes(),[]);
  }
});

test("lost or inconsistent execution receipts prompt checking recent records and never retry",async t=>{
  for(const answer of [null,{...result,changes:[]},{...result,outputs:[]},
    {...result,outputs:[{...result.outputs[0],beforeSha256:digest("e")}]},{...result,archiveSha256:"bad"},
    {...result,metrics:[{...result.metrics[0],node:"other"}]},{...result,cost:{originalMs:-1,variantMs:25}},
    {...result,metrics:[{...result.metrics[0],path:"other.json"}]},{...result,metrics:[{...result.metrics[0],delta:"125"}]}]){
    let recent=[];
    const v=await open(t,{reply:(kind,args)=>{
      if(kind==="preview")return {...preview(args.changes.evaluate?changed:original),recent};
      if(kind==="run"){
        if(!answer)throw Error("PRIVATE PATH");
        return {ok:true,...scope,result:answer};
      }
    }});
    await v.edit("threshold","2");await v.click("preview");await v.click("run");
    assert.ok(v.phase("error"),"unacknowledged or malformed result cannot be published");
    assert.match(v.phase("error").textContent,/近期|最近/);
    assert.doesNotMatch(v.phase("error").textContent,/PRIVATE PATH/);
    assert.ok(!v.button("run") && !v.button("download"));
    recent=[result];await v.click("close");await v.click("open");
    assert.ok(v.find("data-variant-recent","true") && v.find("data-variant-result",result.id));
    assert.equal(v.writes().length,1);
  }
});

test("archives require exact name, digest, payload and live project scope",async t=>{
  let answer;
  const v=await open(t,{reply:kind=>{
    if(kind==="result")return answer;
    if(kind==="preview")return {...preview(original),recent:[result]};
  }});
  for(answer of [{...file,name:"other.zip"},{...file,sha256:digest("f")},{...file,base64:"UEsDBLAA"},
    {...file,resultId:"9".repeat(32)},{...file,workflowId:"other"}]){
    await v.click("download");
    assert.equal(v.downloads.length,0);
    assert.match(v.phase("preview").textContent,/下载|导出/);
  }
  const pending=Promise.withResolvers();
  answer=pending.promise;
  await v.click("download");await v.draw({session:{id:"elsewhere"}});
  pending.resolve(file);await settle();
  assert.equal(v.downloads.length,0);
});

test("switching permissions or closing drops late reads, old approval callbacks and stale results",async t=>{
  const pending=Promise.withResolvers();
  let delay=true;
  const v=await open(t,{reply:kind=>kind==="preview" && delay?pending.promise:undefined});
  await v.click("close");pending.resolve(preview(original));await settle();
  assert.ok(!v.button("run"));
  delay=false;await v.click("open");
  const old=v.button("run")._sciautoProps.onClick;
  await v.draw({project:{id:"project",role:"reader"}});old();await settle();
  assert.ok(!v.button("run") && !v.button("open"));
  assert.deepEqual(v.writes(),[]);
});

test("a replacement candidate read invalidates the current copy approval in the same event turn",async t=>{
  const v=await open(t);
  const approve=v.button("run")._sciautoProps.onClick;
  v.reuse("search").fire("click");
  approve();await settle();
  assert.deepEqual(v.writes(),[]);
});

test("copy dispatch owns the busy flag until completion or grant change",async t=>{
  const pending=Promise.withResolvers();
  const v=await open(t,{graph:{outputProtection:undefined},reply:kind=>kind==="run"?pending.promise:undefined});
  const edit=v.field("threshold")._sciautoProps.onInput;
  const close=v.button("close")._sciautoProps.onClick;
  await v.click("run");
  assert.ok(v.ordinary().every(el=>el.disabled));
  assert.ok(v.button("close").disabled && v.reuse("search").disabled);
  close();edit({target:{value:"1"}});await settle();
  assert.ok(v.phase("preview"));
  await v.draw({writable:false});await v.draw({writable:true});
  assert.ok(v.ordinary().every(el=>!el.disabled));
  pending.resolve({ok:true,...scope,result:{...result,changes:[]}});await settle();
  assert.ok(!v.phase("result"));
});

test("matrix arithmetic preserves small exact decimal differences and optional environmental fields",async t=>{
  const plan={...original,nodes:[{id:"load",tool:read,inputs:[],outputs:[]},
    {...program,environment:"local",execution:{transport:"host",timeoutSec:30}},reader],kept:[],largeReferences:[]};
  const comparison={...result,changes:[],metrics:[{...result.metrics[0],before:"0.10000000000000000001",
    after:"0.10000000000000000003",delta:"2E-20"}]};
  const v=await open(t,{graph:{outputProtection:{blocked:true,paths:null}},
    reply:kind=>kind==="preview"?preview(plan):{ok:true,...scope,result:comparison}});
  await v.click("run");
  assert.match(v.find("data-variant-metric","evaluate.accuracy").textContent,/2E-20/);
});

test("verified CSV copies allow file comparison only and never a history citation",async t=>{
  const csv="数据/结果.csv";
  const fileOnly={sourceWorkflowRevision:assessment.sourceWorkflowRevision,outputs:[{...output,path:csv}]};
  const ungraded={...assessment,status:"unverified",reasons:["coverage"],metrics:[],outputs:[],sourceWorkflowRevision:null,
    reviewId:null,cost:{computations:0,historicalMs:null},copyEvidence:fileOnly};
  const plan={...original,protectedFiles:[csv],verifiedOutputs:{[csv]:output.sha256},
    nodes:[{...program,outputs:[csv]},{...reader,inputs:[csv]}]};
  const comparison={...result,changes:[],metrics:[],outputs:[{...result.outputs[0],path:csv}]};
  const v=await open(t,{assessment:ungraded,graph:{outputProtection:{blocked:true,paths:[csv]}},
    reply:kind=>kind==="preview"?preview(plan):{ok:true,...scope,result:comparison}});
  const panel=v.find("data-reuse-assessment","unverified");
  assert.match(panel.textContent,/无可比较指标，仅对照输出文件/);
  assert.doesNotMatch(panel.textContent,/历史证据核对通过/);
  await v.click("run");
  assert.ok(v.find("data-variant-output",csv) && v.phase("result"));
  assert.ok(!v.reuse("cite") && !v.reuse("copy"));
  for(const bad of [{reasons:["runtime"]},{reasons:["coverage","runtime"]},{status:"different"},{copyEvidence:null},
    {copyEvidence:{...fileOnly,sourceWorkflowRevision:"bad"}},{copyEvidence:{...fileOnly,outputs:[]}},
    {copyEvidence:{...fileOnly,outputs:[output,output]}},
    ...[{node:"elsewhere"},{role:"write"},{sha256:"bad"}].map(change=>({copyEvidence:{...fileOnly,outputs:[{...output,...change}]}}))]){
    const invalid=await fixture(t,{assessment:{...ungraded,...bad}});
    await invalid.click("assess");
    assert.ok(!invalid.button("open") && !invalid.reuse("cite"));
  }
});

test("a late output conflict from the original dispatch immediately closes both run controls",async t=>{
  const v=await fixture(t,{graph:{outputProtection:undefined},reply:kind=>{
    if(kind==="workflow-node")throw Object.assign(Error("PRIVATE PATH"),{code:"experiment_protected"});
  }});
  v.ordinary()[0].fire("click");await settle();
  assert.ok(v.find("data-output-protection","blocked"));
  assert.ok(v.ordinary().every(button=>button.disabled));
  assert.doesNotMatch(v.box.textContent,/PRIVATE PATH/);
  assert.equal(v.writes().length,1);
});

test("a malformed or duplicated recent bundle does not expose another run or download",async t=>{
  for(const recent of [[result,result],[{...result,changes:[{...result.changes[0],before:"7"}]}],
    [{...result,metrics:[result.metrics[0],result.metrics[0]]}],[{...result,createdAt:"invalid"}]]){
    const v=await open(t,{reply:()=>({...preview(original),recent})});
    assert.ok(v.phase("error") && !v.button("run") && !v.button("download"));
  }
});
