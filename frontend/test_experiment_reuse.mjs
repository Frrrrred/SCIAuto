import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{InlineWorkflowsPanel}]=await loadShell("../ui/dag-workflow.js");
const sha=s=>s.repeat(64);
const target={workflowId:"draft",workflowRevision:sha("1")};
const draft={id:target.workflowId,workflowRevision:target.workflowRevision,chatId:"chat",totalCount:1,doneCount:0,
  status:"ready",pendingNodes:["run"]};
const source={versionId:sha("2"),workflowId:"former",createdAt:"2026-12-17T00:01:02Z",match:"candidate"};
const similar={...source,versionId:sha("3"),match:"similar"};
const page={ok:true,...target,items:[source,similar],offset:0,total:2,limit:20,scanned:2};
const output={path:"结果 文件夹/实验结果."+("sample".repeat(24))+".json",sha256:sha("4"),node:"run",role:"compute"};
const metric={node:"run",metric:"accuracy",unit:"%",datasetSha256:sha("a"),splitSha256:sha("b"),sampleSha256:sha("c"),
  sourceSha256:output.sha256};
const assessment={ok:true,...target,versionId:source.versionId,status:"eligible",reasons:[],reviewId:sha("5"),
  outputs:[output],metrics:[metric],sourceWorkflowRevision:sha("6"),cost:{computations:1,historicalMs:1234}};
const reference=[
  "SCIAuto 已核验本地结果引用（仅限声明的输入、输出与执行回执，未独立复现或核验当前依赖包）",
  "实验版本 "+source.versionId,"流程 former","流程修订 "+sha("6"),
  "计算输出 run · "+JSON.stringify(output.path)+"  SHA-256 "+output.sha256,
  "仅引用原实验范围，不代表新运行或独立复现","待审流程 draft "+target.workflowRevision,
  "run · accuracy (%)  数据 "+metric.datasetSha256+"  划分 "+metric.splitSha256+"  样本 "+metric.sampleSha256+"  来源 "+metric.sourceSha256,
].join("\n");
const cited={...assessment,reference};
const rejected={...assessment,status:"different",reasons:["code","scope"],reviewId:null,outputs:[],metrics:[],
  sourceWorkflowRevision:null,cost:{computations:0,historicalMs:null}};
const program={id:"run",language:"python",environment:"local",code:"print(123)",inputs:["x"],outputs:[output.path],
  retries:0,checkpointId:""};
const approval={workflowRevision:target.workflowRevision,reviewId:"a".repeat(32),nodes:[program]};
const settle=async()=>{await tick();await tick();};

async function render(t,options={}) {
  const v=mount(t),calls=[];
  const workflow={...draft,...options.workflow};
  const request=async (route,{op,project,args})=>{
    assert.equal(route,"lab-resources");
    assert.equal(op,"r18-front");
    calls.push({project,...args});
    if(args.action==="workflows-list")return {workflows:[workflow,{...draft,id:"other",status:"complete"}]};
    if(args.action==="workflow-topology")return {...target,workflowId:args.workflowId,status:"ready",hasExperimentHistory:true,
      nodes:[{id:"run",tool:"sciauto_run_python",status:"ready",after:[]}],edges:[],...options.graph};
    if(args.action==="workflow-node")return args.programApproval?{ok:true}:{ok:false,programReview:approval};
    const kind=args.action.replace("workflow-experiment-","");
    const result=options.reply?.(kind,args);
    return result===undefined?{candidates:page,assess:assessment,cite:cited}[kind]:result;
  };
  const draw=async props=>{
    v.root.render(h(InlineWorkflowsPanel,{request,project:{id:"p",role:"owner",generation:2},session:{id:"chat"},
      writable:true,showBuilder:true,...props}));
    await settle();
  };
  const button=id=>v.find("data-reuse-action",id);
  const click=async id=>{
    const el=button(id);
    assert.ok(el && !el.disabled,"expected available "+id);
    el.fire("click");await settle();
  };
  await draw(options.props);
  return {...v,draw,calls,button,click,phase:name=>v.find("data-experiment-reuse",name),
    queries:()=>calls.filter(c=>c.action.startsWith("workflow-experiment-")),
    executions:()=>calls.filter(c=>c.action==="workflow-node"),
    run:()=>v.box.all().find(n=>n.tagName==="BUTTON" && n.textContent.includes("运行就绪步骤"))};
}

test("only a pristine, matching, same-chat draft with a history hint starts one read-only candidate lookup",async t=>{
  const v=await render(t);
  assert.deepEqual(v.queries(),[{project:"p",chat:"chat",action:"workflow-experiment-candidates",...target,offset:0}]);
  assert.match(v.phase("candidates").textContent,/候选.*相似/);
  assert.match(v.phase("candidates").textContent,/独立复现/);
  assert.match(v.phase("candidates").textContent,/输出路径.*另存或备份.*审批.*覆盖.*不能.*独立复现/);
  assert.ok(!v.button("cite") && !v.button("copy"));
  assert.equal(v.button("assess").attrs["data-version-id"],source.versionId);
  assert.equal(v.button("assess").attrs["data-match"],"candidate");
  await v.draw();
  assert.equal(v.queries().length,1);
  assert.deepEqual(v.executions(),[]);
  for(const options of [{workflow:{chatId:"other"}},{workflow:{status:"complete"}},{workflow:{doneCount:1}},
    {workflow:{hasCompletedOutputs:true}},{workflow:{unsettledNodes:{run:{state:"effect_unknown"}}}},
    {workflow:{gatedNodes:["run"]}},{workflow:{staleNodes:["run"]}},
    {props:{project:{id:"p",role:"reader"}}},
    {props:{writable:false}},{graph:{workflowRevision:sha("0")}},{graph:{workflowId:"wrong"}},
    {graph:{reuseSupported:false}},{graph:{nodes:[{id:"run",status:"ready",historicalCount:1}]}}]){
    const other=await render(t,options);
    assert.deepEqual(other.queries(),[]);
    assert.ok(!other.button("assess") && !other.button("search"));
  }
});

test("manual lookup and paging count scanned history, not only matching rows",async t=>{
  const v=await render(t,{graph:{hasExperimentHistory:false},reply:(kind,args)=>{
    if(kind==="candidates")return {...page,total:23,offset:args.offset,scanned:args.offset?3:20,items:args.offset?[source]:[]};
  }});
  assert.deepEqual(v.queries(),[]);
  await v.click("search");
  assert.match(v.phase("empty").textContent,/本页.*20.*23/);
  assert.ok(!v.button("assess"));
  await v.click("next");
  assert.equal(v.queries().at(-1).offset,20);
  assert.match(v.phase("candidates").textContent,/3.*23/);
  await v.click("previous");
  assert.equal(v.queries().at(-1).offset,0);
  await v.click("close");
  assert.ok(!v.button("next"));
  assert.ok(v.run() && !v.run().disabled);
});

test("explicit assessment and citation bind full evidence, scope and historical cost, never an execution",async t=>{
  const v=await render(t);
  await v.click("assess");
  const expected={project:"p",chat:"chat",...target,versionId:source.versionId};
  assert.deepEqual(v.queries().at(-1),{...expected,action:"workflow-experiment-assess"});
  const panel=v.find("data-reuse-assessment","eligible");
  assert.equal(panel.attrs["data-version-id"],source.versionId);
  assert.match(panel.textContent,/原实验.*范围/);
  assert.doesNotMatch(panel.textContent,/已节省|已经复现|等价实验/);
  assert.equal(v.find("data-reuse-metric","run").tagName,"DETAILS");
  for (const key of ["datasetSha256","splitSha256","sampleSha256","sourceSha256"])
    assert.equal(v.find("data-reuse-hash",key).textContent,metric[key]);
  assert.ok(v.find("data-reuse-output",output.path).textContent.includes(output.path));
  assert.equal(v.find("data-reuse-hash","sha256").textContent,output.sha256);
  assert.equal(v.find("data-reuse-hash","sourceWorkflowRevision").textContent,assessment.sourceWorkflowRevision);
  assert.match(v.find("data-reuse-output",output.path).textContent,/计算输出 run/);
  assert.match(v.find("data-reuse-cost","true").textContent,/历史计算.*1.*1234.*毫秒/);
  assert.match(v.find("data-reuse-cost","true").textContent,/Python.*合计.*墙钟.*未估算节省/);
  assert.ok(!v.find("data-reuse-reference","true"));
  await v.click("cite");
  assert.deepEqual(v.queries().at(-1),{...expected,action:"workflow-experiment-cite",reviewId:assessment.reviewId,purpose:"reference"});
  const text=v.find("data-reuse-reference","true");
  assert.ok(text,"verified citation appears");
  assert.equal(text.value,reference);
  assert.ok(text.readOnly);
  assert.ok(v.phase("cited") && !v.run().disabled);
  assert.deepEqual(v.executions(),[]);
  let copied,selected=false;
  text.select=()=>{selected=true;};
  const previous=Object.getOwnPropertyDescriptor(globalThis,"navigator");
  const clipboard={writeText:async()=>{throw Error("denied");}};
  Object.defineProperty(globalThis,"navigator",{value:{clipboard},configurable:true});
  t.after(()=>{if(previous)Object.defineProperty(globalThis,"navigator",previous);else delete globalThis.navigator;});
  await v.click("copy");
  assert.ok(selected);
  assert.match(v.phase("cited").textContent,/Ctrl\+C/);
  clipboard.writeText=async value=>{copied=value;};
  await v.click("copy");
  assert.equal(copied,reference);
  assert.equal(v.queries().length,3);
  const staleCopy=v.button("copy")._sciautoProps.onClick;
  copied=null;
  v.run().fire("click");
  await staleCopy();await settle();
  assert.equal(copied,null);
});

test("incomplete and nonmatching results explain why no citation is offered",async t=>{
  let result;
  const v=await render(t,{reply:kind=>kind==="assess"?result:undefined});
  for(const [status,reasons,pattern] of [["different",["code","scope"],/脚本.*写入/],["changed",["upstream"],/原实验声明的输入或输出已变化/],
    ["unverified",["runtime"],/运行环境.*缺失/],
    ["different",["dependencies"],/步骤依赖不同或文件传递顺序未明确/],
    ["unverified",[],/请重新检查原实验/],
    ["unverified",["coverage","private-secret"],/数据.*样本/]]){
    result={...rejected,status,reasons};
    await v.click("assess");
    const panel=v.find("data-reuse-assessment",status);
    assert.match(panel.textContent,pattern);
    assert.doesNotMatch(panel.textContent,/private-secret/);
    assert.ok(!v.button("cite") && !v.run().disabled);
  }
  result={...assessment,cost:{computations:1,historicalMs:null}};
  await v.click("assess");
  assert.match(v.find("data-reuse-cost","true").textContent,/耗时未记录/);
});

test("late lookups do not delay the normal one-use batch approval or restore stale candidates",async t=>{
  const waiting=Promise.withResolvers();
  const v=await render(t,{reply:kind=>kind==="candidates"?waiting.promise:undefined});
  assert.ok(v.phase("loading") && !v.run().disabled);
  v.run().fire("click");await settle();
  const command={project:"p",chat:"chat",...target,action:"workflow-node",node:"",nodeOp:"resume_workflow"};
  assert.deepEqual(v.executions(),[command]);
  waiting.resolve(page);await settle();
  assert.ok(!v.button("assess"));
  const confirm=v.find("data-confirm-program","true");
  assert.ok(confirm);
  confirm.fire("click");confirm.fire("click");await settle();
  assert.deepEqual(v.executions(),[command,{...command,programApproval:{workflowRevision:target.workflowRevision,
    reviewId:approval.reviewId,nodes:["run"]}}]);
});

test("query errors and invalid pages are local, retryable and never disable original execution",async t=>{
  let result=()=>{throw Error("PRIVATE PATH");};
  const v=await render(t,{reply:()=>result()});
  for(const bad of [{...page,workflowRevision:sha("f")},{...page,items:[source,source]},
    {...page,scanned:0},{...page,scanned:3},{...page,items:[{...source,match:"verified"}]}]){
    assert.ok(v.phase("error") && !v.run().disabled);
    assert.doesNotMatch(v.phase("error").textContent,/PRIVATE PATH/);
    result=()=>bad;await v.click("search");
  }
  assert.ok(v.phase("error") && !v.button("assess"));
  result=()=>page;await v.click("search");
  assert.ok(v.button("assess"));
});

test("malformed assessments and changed citations fail closed and discard previous references",async t=>{
  let assess=assessment,cite=cited;
  const v=await render(t,{reply:kind=>({assess,cite})[kind]});
  for(assess of [{...assessment,versionId:similar.versionId},{...assessment,reviewId:null},
    {...assessment,reasons:null},{...assessment,reasons:[false]},{...assessment,cost:null},
    {...assessment,cost:{computations:1,historicalMs:-1}},{...assessment,metrics:[{...metric,unit:"a\nb"}]},
    {...assessment,cost:{computations:2,historicalMs:55}},
    {...assessment,metrics:[]},{...assessment,outputs:[]},{...assessment,outputs:[output,output]},
    {...assessment,metrics:[{...metric,sampleSha256:"bad"}]},{...assessment,cost:{computations:0,historicalMs:10}},
    {...rejected,outputs:[output]},{...rejected,sourceWorkflowRevision:sha("e")},{...assessment,sourceWorkflowRevision:null},
    {...assessment,status:["eligible"]},{...assessment,outputs:[{...output,role:"other"}]},
    {...assessment,outputs:[{...output,role:"write"}]},{...assessment,metrics:[{...metric,sourceSha256:sha("e")}]},
    {...assessment,metrics:[{...metric,node:"missing"}]},
    ...["1run","_run","x".repeat(49)].map(node=>({...assessment,outputs:[{...output,node}],metrics:[{...metric,node}]}))]){
    await v.click("assess");
    assert.ok(v.phase("error") && !v.button("cite"));
  }
  assess=assessment;
  for(cite of [{...cited,reviewId:sha("0")},{...cited,outputs:[{...output,sha256:sha("e")}]},
    {...cited,reference:reference.replace(sha("6"),sha("7"))},
    {...cited,sourceWorkflowRevision:sha("7"),reference:reference.replace(sha("6"),sha("7"))},
    {...cited,reference:reference.replace("来源 "+metric.sourceSha256,"来源 "+sha("e"))},
    {...cited,metrics:[{...metric,unit:"s"}]},{...cited,cost:{computations:2,historicalMs:55}},
    ...[source.versionId,source.workflowId,output.path,output.sha256,metric.sampleSha256,metric.datasetSha256,
      metric.splitSha256,target.workflowRevision,"仅引用原实验范围"].map(part=>({...cited,reference:reference.replace(part,"wrong")}))]){
    await v.click("assess");await v.click("cite");
    assert.ok(v.phase("error") && !v.button("copy") && !v.button("cite"));
    assert.ok(!v.find("data-reuse-reference","true"));
  }
  cite=cited;
  await v.click("assess");await v.click("cite");await v.click("assess");
  assert.ok(!v.find("data-reuse-reference","true"));
  assert.deepEqual(v.executions(),[]);
});

test("closing, changing grants and switching chat invalidate pending and stale query callbacks",async t=>{
  let pending=Promise.withResolvers();
  const v=await render(t,{reply:kind=>kind==="assess"?pending.promise:undefined});
  const stale=v.button("assess")._sciautoProps.onClick;
  stale();stale();await settle();
  assert.ok(v.phase("assessing") && !v.run().disabled);
  assert.equal(v.queries().length,2);
  await v.click("close");
  pending.resolve(assessment);await settle();
  stale();await settle();
  assert.ok(!v.button("cite") && !v.button("assess"));
  assert.equal(v.queries().length,2);
  await v.click("search");
  pending=Promise.withResolvers();
  await v.click("assess");
  await v.draw({project:{id:"p",role:"owner",generation:3}});
  pending.resolve(assessment);await settle();
  assert.ok(!v.button("cite"));
  await v.draw({session:{id:"chat",toolEventStream:{generation:3}}});
  assert.ok(!v.button("cite"));
  await v.click("assess");
  const cite=v.button("cite")._sciautoProps.onClick;
  const close=v.button("close")._sciautoProps.onClick;
  await v.draw({session:{id:"other"}});
  cite();close();await settle();
  assert.ok(!v.button("cite") && !v.button("assess"));
  assert.ok(!v.queries().some(c=>c.action.endsWith("-cite")));
});

test("a citation must retain the signed-off scope and identify each computation with an actual DAG identifier",async t=>{
  let answer=cited;
  const v=await render(t,{reply:kind=>kind==="cite"?answer:undefined});
  for(const from of ["计算输出 1run","计算输出 _run","计算输出 "+"x".repeat(49),"计算输出 another","辅助写入 run",""]){
    answer={...cited,reference:reference.replace("计算输出 run · ",from?from+" · ":"")};
    await v.click("assess");await v.click("cite");
    assert.ok(v.phase("error") && !v.find("data-reuse-reference","true"),from);
  }
  answer={...cited,reference:reference.replace("未独立复现或核验当前依赖包","已独立复现")};
  await v.click("assess");await v.click("cite");
  assert.ok(v.phase("error") && !v.find("data-reuse-reference","true"));
});

test("an approved or previously active graph never starts an automatic duplicate check",async t=>{
  for(const graph of [{approvedGates:{run:{approved:true}}},{nodes:[{id:"run",status:"running"}]},
    {nodes:[{id:"run",status:"failed"}]}]){
    const v=await render(t,{graph});
    assert.deepEqual(v.queries(),[]);
  }
});

test("a denied fresh citation clears the old assessment and does not expose untrusted error text",async t=>{
  const v=await render(t,{reply:kind=>{
    if(kind==="cite")throw Object.assign(Error("PRIVATE PATH"),{code:"experiment_review_changed"});
  }});
  await v.click("assess");await v.click("cite");
  assert.match(v.phase("error").textContent,/证据.*变化/);
  assert.doesNotMatch(v.phase("error").textContent,/PRIVATE PATH/);
  assert.ok(!v.button("cite") && !v.button("copy"));
});

test("auxiliary writes preserve their own node and escaped path, and metrics cover each computation output",async t=>{
  const write={role:"write",node:"prep_1",path:'结果 文件夹/引号"和\\路径.csv',sha256:sha("d")};
  const second={...output,path:"second.json",sha256:sha("e")};
  const report={...assessment,outputs:[write,output,second],metrics:[metric,{...metric,sourceSha256:second.sha256}]};
  const rows=reference.split("\n");
  rows.splice(4,1,"辅助写入 prep_1 · "+JSON.stringify(write.path)+"  SHA-256 "+write.sha256,
    rows[4],"计算输出 run · "+JSON.stringify(second.path)+"  SHA-256 "+second.sha256);
  rows.push(rows.at(-1).replace(metric.sourceSha256,second.sha256));
  const ref=rows.join("\n");
  let assess=report,cite={...report,reference:ref};
  const nodes=[{id:"prep_1",status:"ready",tool:"sciauto_write_file"},{id:"prep_2",status:"ready",tool:"sciauto_write_file"},
    {id:"run",status:"pending",tool:"sciauto_run_python"}];
  const v=await render(t,{reply:kind=>({assess,cite})[kind],graph:{nodes},workflow:{totalCount:nodes.length}});
  await v.click("assess");await v.click("cite");
  assert.equal(v.find("data-reuse-reference","true").value,ref);
  for(const node of ["prep_2","run"]){
    cite={...report,outputs:[{...write,node},output,second],reference:ref.replace("prep_1",node)};
    await v.click("assess");await v.click("cite");
    assert.ok(v.phase("error") && !v.button("copy"));
  }
  assess={...report,metrics:[metric,metric]};
  await v.click("assess");
  assert.ok(v.phase("error") && !v.button("cite"));
});

test("a coherent but foreign output fails against known draft nodes and tools without blocking original approval",async t=>{
  for(const node of [{id:"another",tool:"sciauto_run_python"},{id:"run",tool:"sciauto_write_file"},
    {id:"run",tool:"sciauto_read_file"}]){
    const v=await render(t,{graph:{nodes:[{...node,status:"ready"}]}});
    await v.click("assess");
    assert.ok(v.phase("error") && !v.button("cite") && !v.run().disabled);
  }
  const old=await render(t,{graph:{nodes:[{id:"run",status:"ready"}]}});
  await old.click("assess");
  assert.ok(old.button("cite"));
  const node="1foreign";
  const graph={nodes:[{id:node,tool:"sciauto_run_python",status:"ready"}]};
  const fake={...assessment,metrics:[{...metric,node}],outputs:[{...output,node}]};
  const invalid=await render(t,{graph,reply:kind=>kind==="assess"?fake:undefined});
  await invalid.click("assess");
  assert.ok(invalid.phase("error") && !invalid.button("cite"));
});
