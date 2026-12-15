import test from "node:test";
import assert from "node:assert/strict";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";
const [{EnvironmentChecks,createEnvironmentView,useEnvironment}]=await loadShell("../ui/environment-checks.js");
const upload="a".repeat(32), revision="0".repeat(64), changed="1".repeat(64);
const empty={ok:true,revision,packages:[],basePackages:[{name:"numpy",version:"2.2.6"}],canRollback:false};
const added={...empty,revision:changed,packages:[{name:"sample",version:"1.2"}],canRollback:true};

function report(state="ready"){
  const ok=state==="ready";
  const components=[{id:"science-runner",label:"science-runner",state,ok,pythonVersion:"3.12.9",rVersion:"4.5.0",
    capabilities:{python:true,Rscript:true},pythonModules:{numpy:true}},
    {id:"typesetter",label:"typesetter",state:"ready",ok:true,capabilities:{xelatex:true,typst:true}}];
  return {containerMode:true,safeMode:false,checks:[
    {id:"python",label:"Python",detail:"Python 3.12.16",status:"ok"},
    {id:"r",label:"R 环境",detail:ok?"R 4.5.0":"未能检测",status:ok?"ok":"warn"},
    {id:"tex_typst",label:"排版",status:"ok",components:[{id:"xelatex",label:"XeLaTeX",ok:true},{id:"typst",label:"Typst",ok:true}]},
    {id:"container_sidecars",label:"服务",status:ok?"ok":"warn",components},
  ]};
}

async function screen(t,handle=()=>empty,doctor=report()){
  const {root,find,box}=mount(t),calls=[],view=createEnvironmentView();
  const request=async (route,{project,op,args})=>{
    assert.equal(route,"lab-resources");
    if(op==="r16-doctor")return doctor;
    assert.equal(op,"r16-science-packages");
    calls.push({project,...args});
    return handle(args,project);
  };
  function Page({project,writable}){
    const environment=useEnvironment(request,project,true,view);
    return h(EnvironmentChecks,{environment,writable});
  }
  async function render(project="p",writable=true){
    root.render(h(Page,{project,writable}));await tick();await tick();
  }
  await render();
  const click=async node=>{assert.ok(node,box.textContent);node.fire("click");await tick();await tick();};
  const card=id=>click(find("data-environment-check",id));
  const action=id=>find("data-package-action",id);
  async function choose(...files){
    const input=action("files");assert.ok(input);
    input.files=files;input.fire("input");await tick();
  }
  return {card,choose,click,action,calls,box,render,find};
}

test("a service-only snapshot cannot read packages on a default project",async t=>{
  const doctor={...report(),scienceScope:"service"};
  const v=await screen(t,()=>empty,doctor);
  await v.render("default");
  await v.card("r");
  assert.equal(v.calls.length,0);
  assert.equal(v.find("aria-label","项目包管理"),undefined);
  assert.match(v.box.textContent,/选择项目/);
});

test("desktop only opens mapped project packages, without writes in read-only sessions",async t=>{
  const doctor={...report(),containerMode:false,scienceScope:"project"};
  const v=await screen(t,()=>empty,doctor);
  await v.render("example",false);
  await v.card("python");
  assert.equal(v.action("files"),undefined);
  assert.deepEqual(v.calls,[{project:"example",action:"list",language:"python"}]);
  doctor.scienceScope="unmapped";
  doctor.checks=doctor.checks.filter(c=>c.id!=="container_sidecars");
  await v.render("detached");
  assert.equal(v.find("aria-label","项目包管理"),undefined);
  assert.equal(v.calls.length,1);
});

test("the execution container owns tool status and the project package inventory",async t=>{
  const v=await screen(t);
  await v.card("tex_typst");
  assert.doesNotMatch(v.box.textContent,/结果来自工作台容器/);
  await v.card("python");
  assert.match(v.box.textContent,/3\.12\.9/);
  assert.match(v.box.textContent,/numpy.*2\.2\.6/);
  assert.match(v.box.textContent,/Linux/);
  assert.deepEqual(v.calls,[{project:"p",action:"list",language:"python"}]);
  await v.card("r");
  assert.match(v.box.textContent,/4\.5\.0/);
  assert.equal(v.action("files").attrs.accept,".tar.gz");
  assert.match(v.box.textContent,/源码包/);
  assert.equal(v.calls.at(-1).language,"r");
});

test("confirm a batch, keep progress when navigating, verify imported packages and roll back",async t=>{
  const wait=Promise.withResolvers();
  let current=empty;
  const v=await screen(t,args=>{
    if(args.action==="begin")return wait.promise;
    if(args.action==="chunk")return {ok:true,offset:args.offset+atob(args.encoded).length};
    if(args.action==="install")current=added;
    if(args.action==="rollback")current=empty;
    return current;
  });
  await v.card("python");
  const name="sample-1.2-py3-none-any.whl";
  await v.choose(new File([new Uint8Array(393218)],name),new File(["abc"],"dep-1-py3-none-any.whl"));
  assert.equal(v.calls.length,1);
  await v.click(v.action("confirm"));
  assert.deepEqual(v.calls[1],{action:"begin",language:"python",project:"p",revision,confirmed:true,
    files:[{name,size:393218},{name:"dep-1-py3-none-any.whl",size:3}]});
  await v.card("r");await v.card("python");
  assert.match(v.box.textContent,/准备|上传/);
  await v.render("other");
  assert.doesNotMatch(v.box.textContent,/sample-1\.2/);
  wait.resolve({ok:true,upload});
  for(let i=0;i<30&&!v.calls.some(c=>c.action==="install");i++)await tick();
  await tick();
  assert.deepEqual(v.calls.filter(a=>a.action==="chunk").map(a=>[a.index,a.offset,a.upload,a.project]),
    [[0,0,upload,"p"],[0,393216,upload,"p"],[1,0,upload,"p"]]);
  assert.equal(v.calls.filter(c=>c.project==="p").at(-1).action,"list");
  assert.doesNotMatch(v.box.textContent,/sample/);
  await v.render();
  assert.match(v.box.textContent,/sample.*1\.2/);
  await v.click(v.action("rollback"));
  await v.click(v.action("confirm"));
  assert.deepEqual(v.calls.at(-2),{project:"p",action:"rollback",language:"python",revision:changed,confirmed:true});
  assert.doesNotMatch(v.box.textContent,/sample/);
});

test("failed chunks stay retryable without automatic replay",async t=>{
  const v=await screen(t,a=>a.action==="begin"?{ok:true,upload}:a.action==="chunk"?{ok:false,error:"空间不足"}:empty);
  await v.card("r");
  await v.choose(new File(["data"],"bad.whl"));
  assert.match(v.box.textContent,/tar\.gz/);
  assert.equal(v.action("confirm"),undefined);
  await v.choose(new File(["data"],"sample_1.0.tar.gz"));
  await v.click(v.action("confirm"));
  assert.match(v.box.textContent,/空间不足/);
  assert.equal(v.calls.filter(c=>c.action==="begin").length,1);
  await v.click(v.action("confirm"));
  assert.equal(v.calls.filter(c=>c.action==="begin").length,2);
  assert.ok(!v.calls.some(c=>c.action==="install"));
});

for(const [state,label] of [["legacy","更新"],["unauthorized","认证"],["wrong_role","不匹配"],["offline","离线"]]){
 test("unavailable science service is explained: "+state,async t=>{
   const v=await screen(t,()=>empty,report(state));
   await v.card("r");
   assert.match(v.box.textContent,new RegExp(label));
   assert.equal(v.action("files"),undefined);
   assert.equal(v.calls.length,0);
 });
}
test("only a writable project can import packages",async t=>{
  const v=await screen(t);
  await v.render("p",false);await v.card("python");
  assert.equal(v.action("files"),undefined);
  await v.render("");
  assert.equal(v.action("files"),undefined);
  assert.match(v.box.textContent,/打开项目|选择项目/);
});

test("stale and invalid inventories never enable a write",async t=>{
  let result={...empty,revision:""};
  const v=await screen(t,()=>result);
  await v.card("python");
  assert.equal(v.action("files"),undefined);
  result={...empty,packages:[null]};
  await v.click(v.action("refresh"));
  assert.equal(v.action("files"),undefined);
  result=empty;
  await v.click(v.action("refresh"));
  assert.ok(v.action("files"));
});

test("a successful write followed by failed verification retries only the read",async t=>{
  let count=0;
  const v=await screen(t,a=>{
    if(a.action==="rollback")return empty;
    count++;
    return count===1?added:count===2?{ok:false,error:"复检超时"}:empty;
  });
  await v.card("r");
  await v.click(v.action("rollback"));
  await v.click(v.action("confirm"));
  assert.match(v.box.textContent,/复检未完成/);
  assert.equal(v.action("confirm"),undefined);
  await v.click(v.action("refresh"));
  assert.deepEqual(v.calls.map(a=>a.action),["list","rollback","list","list"]);
});

test("file count, size, duplicates and invalid acknowledgements fail before installation",async t=>{
  const v=await screen(t,a=>a.action==="begin"?{ok:true,upload}:a.action==="chunk"?{ok:true,offset:1000}:empty);
  await v.card("r");
  const pkg=new File(["data"],"sample.tar.gz");
  for(const files of [[pkg,pkg],[new File([],"sample.tar.gz")],[{name:pkg.name,size:134217729}],Array(17).fill(pkg)]){
    await v.choose(...files);
    assert.equal(v.action("confirm"),undefined);
  }
  await v.choose(pkg);
  await v.click(v.action("cancel"));
  assert.equal(v.calls.length,1);
  await v.choose(pkg);
  await v.click(v.action("confirm"));
  assert.match(v.box.textContent,/接收不完整/);
  assert.deepEqual(v.calls.map(a=>a.action),["list","begin","chunk"]);
});

test("updated R runtime orders project dependencies and identifies the active revision", async t=>{
  const v=await screen(t,()=>({...added,dependencyOrder:"description"}));
  await v.card("r");
  assert.ok(v.box.textContent.includes(added.revision.slice(0,12)));
  await v.choose(new File(["abc"],"app_1.tar.gz"),new File(["abc"],"util_1.tar.gz"));
  assert.match(v.box.textContent,/自动.*依赖/);
  assert.equal(v.action("earlier-1"),undefined);
  assert.ok(v.action("confirm"));
});

test("safe mode preserves package inspection without exposing upload or rollback",async t=>{
  const v=await screen(t,()=>added,{...report(),safeMode:true});
  await v.card("python");
  assert.match(v.box.textContent,/安全模式/);
  assert.match(v.box.textContent,/sample/);
  assert.equal(v.action("files"),undefined);
  assert.equal(v.action("rollback"),undefined);
});

test("R source dependencies can be moved before their dependents prior to upload",async t=>{
  const v=await screen(t,a=>a.action==="begin"?{ok:true,upload}:a.action==="chunk"?{ok:true,offset:3}:empty);
  await v.card("r");
  await v.choose(new File(["abc"],"app_1.tar.gz"),new File(["abc"],"util_1.tar.gz"));
  await v.click(v.action("earlier-1"));
  await v.click(v.action("confirm"));
  assert.deepEqual(v.calls[1].files.map(f=>f.name),["util_1.tar.gz","app_1.tar.gz"]);
});

test("the Python card can still show verified modules when the package service fails",async t=>{
  const v=await screen(t,()=>({ok:false,error:"挂载失败"}));
  await v.card("python");
  assert.match(v.box.textContent,/numpy/);
  assert.match(v.box.textContent,/挂载失败/);
  assert.equal(v.action("files"),undefined);
});
