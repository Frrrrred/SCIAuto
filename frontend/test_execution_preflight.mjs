import assert from "node:assert/strict";
import test from "node:test";
import {h,loadShell,mount,tick} from "./tests/shell_dom.mjs";

const [{ResearchComposerDock},{ConversationWorkspace}] = await loadShell(
  "components/shell-chrome.js", "workspaces/conversation-workspace.js");

async function dock(t, props = {}) {
  const {root,find} = mount(t);
  const items = [{id:"a",label:"Primary",window:120000},{id:"b",label:"Reviewer"}];
  root.render(h("section",null,h(ResearchComposerDock,{
    sessionModel:"a",catalog:{items},projectId:"demo",sessionId:"one",writable:true,
    draft:"均值",permPreset:"ask",...props,
  })));
  await tick();
  return find("data-execution-preflight","true")?.textContent;
}

test("routine or blocked drafts have no extra prompt",async t=>{
  assert.equal(await dock(t),undefined);
  assert.equal(await dock(t,{utilPct:null,softPct:null}),undefined);
  assert.equal(await dock(t,{submitBlocked:true,permPreset:"auto_edit"}),undefined);
  assert.equal(await dock(t,{draft:"",permPreset:"sandbox_auto"}),undefined);
});

test("automatic goal previews disclose the two possible requests, route and permissions",async t=>{
  for(const props of [{draft:"/goal 请并行核查实验方法和绘图结果"},{agentMode:"multi"},
    {agentMode:"dual",draft:" /GOAL 并行检查数据与图件"}]){
    const preview=await dock(t,props);
    assert.match(preview,/权限.*同一主模型.*额外.*2 次/);
    assert.doesNotMatch(preview,/Reviewer|独立审校/);
  }
  const explicit=await dock(t,{draft:"/goal 请并行核查实验方法和绘图结果",agentMode:"dual",reviewerModel:"b"});
  assert.match(explicit,/Reviewer.*额外.*2 次/);
  assert.doesNotMatch(explicit,/同一主模型/);
  const selected=await dock(t,{agentMode:"multi",teamSelection:{analyst:"a",review:"b"},reviewerModel:"b"});
  assert.match(selected,/并行分析 Primary.*审校 Reviewer.*额外.*2 次/);
  assert.doesNotMatch(selected,/按需分派/);
  assert.doesNotMatch(await dock(t,{draft:"/plan 先审后做",agentMode:"multi"})||"",/额外/);
});

test("stale reviewers are never previewed as automatic pairing or same-model delegation",async t=>{
  for(const draft of ["核对方法","/goal 并行核查数据和绘图结果"]){
    for(const reviewerModel of ["retired","b"]){
      const preview=await dock(t,{draft,agentMode:"dual",reviewerModel,reviewerSelection:{model:reviewerModel,version:"old"}});
      assert.match(preview,/审校模型.*重新选择/);
      assert.doesNotMatch(preview,/额外|同一主模型|Reviewer/);
    }
  }
});

test("a disabled session reviewer suppresses automatic dispatch warnings unless explicitly overridden",async t=>{
  const props={draft:"/goal 并行核查数据和绘图结果",reviewDisabled:true};
  const inactive=await dock(t,props);
  assert.match(inactive,/审校已关闭.*不自动分派/);
  assert.doesNotMatch(inactive,/额外|同一主模型/);
  assert.match(await dock(t,{...props,agentMode:"dual",reviewerModel:"b"}),/Reviewer.*额外.*2 次/);
});

test("adaptive previews disclose only authorized routes, cost ceiling, and expired selection",async t=>{
  const teamSelection={mode:"adaptive",project:"demo",chat:"one",version:"v",primary:"a",models:[],maxAgents:4};
  const props={agentMode:"multi",teamSelection,catalog:{version:"v",items:[{id:"a",label:"Primary"},{id:"b",label:"Reviewer"}]}};
  const same=await dock(t,props);
  assert.match(same,/本轮.*仅主模型.*额外.*4 次/);
  assert.doesNotMatch(same,/Reviewer|待选择/);
  teamSelection.models=["b"];
  assert.match(await dock(t,props),/本轮.*Reviewer.*额外.*4 次/);
  teamSelection.version="old";
  assert.match(await dock(t,props),/重新选择/);
});

test("official attachment preview names only the content to be sent and never includes filenames",async t=>{
  const id="ccs-via-official--gpt-demo";
  const model={sessionModel:id,catalog:{items:[{id}]}};
  const images=[{name:"confidential-figure.jpeg"}];
  const papers=[{name:"confidential-manuscript.PDF"}];
  const both=[...papers,...images];
  const preview=await dock(t,{...model,stagedFiles:both});
  assert.match(preview,/文件名.*图片.*论文正文.*发送给所选模型/);
  const sources=await dock(t,{...model,stagedFiles:[{name:"private.tex"},{name:"private.BIB"}]});
  assert.match(sources,/文件名.*源码.*参考文献.*发送给所选模型/);
  assert.doesNotMatch(sources,/private|论文正文/);
  assert.doesNotMatch(preview,/confidential/);
  assert.doesNotMatch(await dock(t,{...model,stagedFiles:images}),/论文正文/);
  assert.doesNotMatch(await dock(t,{...model,stagedFiles:papers}),/图片/);
  assert.doesNotMatch(await dock(t,{...model,stagedFiles:[{name:"data.csv"}]}),/发送给所选模型/);
  assert.doesNotMatch(await dock(t,{stagedFiles:both}),/发送给所选模型/);
});

test("before sending, label only the draft estimate and warn on automatic permissions or extra calls",async t=>{
  const preview=await dock(t,{draft:"数".repeat(2000),agentMode:"dual",permPreset:"sandbox_auto",
    stagedFiles:[{name:"sensitive.csv"}]});
  assert.match(preview,/草稿约 1300 Token/);
  assert.match(preview,/未计入.*附件/);
  assert.match(preview,/容器沙箱/);
  assert.match(preview,/额外调用/);
  assert.doesNotMatch(preview,/sensitive|全自动/);
  assert.match(await dock(t,{permPreset:"auto_edit"}),/自动编辑/);
  assert.match(await dock(t,{utilPct:78}),/上下文已用 78%/);
});

test("long terminal output stays bounded until requested and never labels uncertainty as completion",async t=>{
  const {root,box,find}=mount(t);
  const stdout="读取表头"+"测".repeat(8000)+"中段证据"+"试".repeat(8000)+"尾部警告";
  const render=async(project,suffix="")=>{
    const value={command:"run analysis",effectUnknown:true,stdout:stdout+suffix,exitCode:0};
    const messages=[{turn:"t",role:"assistant",content:"检查",tools:[{id:"same",name:"sciauto_run_command",value}]}];
    root.render(h(ConversationWorkspace,{session:{id:"one",messages},activeProject:{id:project}}));
    await tick();
  };
  await render("first");
  assert.ok(box.textContent.length<3000);
  assert.match(box.textContent,/读取表头.*尾部警告/s);
  assert.match(box.textContent,/结果未知/);
  assert.doesNotMatch(box.textContent,/中段证据|Completed/);
  const toggle=()=>find("data-expand-output","terminal");
  toggle().fire("click");await tick();
  assert.ok(box.textContent.includes(stdout));
  await render("second");
  assert.doesNotMatch(box.textContent,/中段证据/);
  toggle().fire("click");await tick();
  await render("second","新内容");
  assert.doesNotMatch(box.textContent,/中段证据/);
  assert.match(box.textContent,/新内容/);
  box.all().find(e=>e.className==="sciauto-worked-hit").fire("click");await tick();
  assert.doesNotMatch(box.textContent,/中段证据/);
  find("data-expand-output","receipt").fire("click");await tick();
  assert.match(box.textContent,/中段证据/);
});

test("large tools are parsed once per revision across previews, new snapshots and draft renders",t=>{
  const {root,box,find}=mount(t);
  const values=Array.from({length:8},(_,i)=>JSON.stringify({marker:"receipt",stdout:"a".repeat(131072),output:"plot"+i+".png"}));
  const parse=JSON.parse;
  let parses=0;
  const draw=()=>{
    const tools=values.map((value,i)=>({id:"id"+i,name:"compute",value}));
    const messages=[{turn:"analysis",role:"assistant",content:"result",tools}];
    root.render(h(ConversationWorkspace,{session:{project:"p",id:"chat",messages},activeProject:{id:"p"}}));
  };
  try {
    JSON.parse=(raw,...rest)=>{
      if(typeof raw==="string" && raw.startsWith('{"marker":"receipt"'))parses++;
      return parse(raw,...rest);
    };
    const start=performance.now();
    for(let i=0;i<13;i++)draw();
    const elapsed=performance.now()-start;
    t.diagnostic("8 × 128 KiB, 13 renders, parse count "+parses+", elapsed "+elapsed.toFixed(1)+" ms");
    assert.ok(find("data-worked-steps","true")&&box.textContent.includes("plot7.png"));
    assert.equal(parses,8);
    values[7]=JSON.stringify({marker:"receipt",output:"changed.png"});
    draw();
    assert.equal(parses,9);
    assert.match(box.textContent,/changed\.png/);
    assert.doesNotMatch(box.textContent,/plot7\.png/);
  }finally{JSON.parse=parse;}
});

test("long conversations retain raw receipts but release unused decoded data",async t=>{
  const {queryObjects}=await import("node:v8");
  if (!queryObjects) return t.skip("This Node runtime cannot measure retained instances");
  const {root,box,find}=mount(t);
  class DecodedPayload {}
  const messages=Array.from({length:24},(_,i)=>({
    role:"assistant",turn:"turn"+i,content:"result",
    tools:[{id:"id"+i,name:"compute",value:JSON.stringify({
      payload:{data:"a".repeat(131072)+"end-of-payload"},output:"report"+i+".pdf",
    })}],
  }));
  const parse=JSON.parse;
  let decoded=0;
  try {
    JSON.parse=(raw,...rest)=>{
      const result=parse(raw,...rest);
      if(result?.payload?.data?.endsWith?.("end-of-payload")){
        Object.setPrototypeOf(result.payload,DecodedPayload.prototype);
        decoded++;
      }
      return result;
    };
    root.render(h(ConversationWorkspace,{session:{project:"p",id:"long",messages},activeProject:{id:"p"}}));
  } finally { JSON.parse=parse; }
  assert.equal(decoded,24);
  assert.match(box.textContent,/report23\.pdf/);
  const retained=queryObjects(DecodedPayload);
  t.diagnostic("24 × 128 KiB, unused decoded payloads retained: "+retained);
  assert.equal(retained,0);
  box.all().find(el=>el.className==="sciauto-worked-hit").fire("click");await tick();
  find("data-expand-output","receipt").fire("click");await tick();
  assert.ok(box.textContent.includes(messages[0].tools[0].value));
});

test("changed tools do not inherit an expanded receipt or reopen an old terminal buffer",async t=>{
  const {root,box,find}=mount(t);
  const out="head"+"x".repeat(2500)+"middle"+"y".repeat(1800)+"tail";
  const value=(cmd,stdout=out)=>JSON.stringify({command:cmd,stdout});
  const draw=(id,raw)=>{
    const messages=[{turn:"turn",role:"assistant",content:"result",tools:[{id,name:"run",value:raw}]}];
    root.render(h(ConversationWorkspace,{session:{project:"p",id:"chat",messages},activeProject:{id:"p"}}));
  };
  const button=()=>box.all().find(el=>el.className==="sciauto-worked-hit");
  draw("one",value("first"));
  button().fire("click");await tick();
  find("data-expand-output","terminal").fire("click");await tick();
  draw("one",value("first"));
  assert.match(box.textContent,/middle/);
  draw("two",value("second"));
  assert.equal(button().attrs["aria-expanded"],"false");
  assert.doesNotMatch(box.textContent,/middle/);
  button().fire("click");await tick();
  find("data-expand-output","terminal").fire("click");await tick();
  draw("two",value("second","changed"));
  assert.equal(button().attrs["aria-expanded"],"false");
  draw("two",value("second"));
  assert.doesNotMatch(box.textContent,/middle/);
});

test("a first continuation cannot run twice or deliver an old job to a clone",async t=>{
  const {root,box}=mount(t),pending=Promise.withResolvers(),calls=[],refresh=[];
  const render=(project,ownContinuation={})=>root.render(h(ConversationWorkspace,{
    session:{id:"same",project,messages:[],ownContinuation},activeProject:{id:project,role:"owner"},
    handoffBoot:{bootstrapPrompt:"Continue"},onRefreshSession:()=>refresh.push(project),
    request:(op,args)=>{calls.push(args);return pending.promise;},
  }));
  const button=text=>box.all().find(e=>e.tagName==="BUTTON" && e.textContent===text);
  render("a");
  const send=button("继续执行");send.fire("click");send.fire("click");await tick();
  assert.equal(calls.length,1);
  render("b");
  pending.resolve({continuationJobId:"previous",continuationStatus:"accepted"});await tick();
  assert.doesNotMatch(box.textContent,/previous/);
  assert.deepEqual(refresh,[]);
  render("b",{continuationJobId:"current",continuationStatus:"accepted",reason:"done"});
  button("查看结果").fire("click");await tick();
  assert.equal(calls.length,1);
  assert.match(box.textContent,/current/);
  assert.deepEqual(refresh,["b"]);
});

test("local package revision is read from the host tool receipt",async t=>{
  const {root,box}=mount(t);
  const record={ok:true,transport:"host",exitCode:0,
    runtime:{language:"python",version:"3.11.16",packageRevision:"e".repeat(64)}};
  const messages=[{turn:"t",role:"assistant",content:"均值",tools:[{name:"sciauto_run_python",value:JSON.stringify(record)}]}];
  root.render(h(ConversationWorkspace,{session:{id:"one",messages},activeProject:{id:"demo"}}));
  await tick();
  assert.match(box.textContent,/本机.*Python 3\.11\.16.*依赖包摘要 eeeeeeee/);
});

test("tool definitions and real results have distinct evidence, including uncertain outcomes",async t=>{
  const {root,box,find}=mount(t);
  const compute=(state)=>({name:"sciauto_run_python",value:JSON.stringify({ok:false,transport:"project_rpc",
    ...state, runtime:{language:"python",version:"3.12.9",packageRevision:"f".repeat(64),projectPackages:true,
      elapsedMs:74,inputSha256:"a".repeat(64)}})});
  const messages=[{turn:"t",role:"assistant",content:"分析",toolLoad:{names:["read","plot","run"],schemaTokens:971},
    tools:[compute({effectUnknown:true}),compute({ok:true,exitCode:0}),compute({exitCode:9})]}];
  root.render(h("section",null,h(ConversationWorkspace,{session:{id:"one",messages},activeProject:{id:"demo"}})));
  await tick();
  assert.match(find("data-loaded-tools","true").textContent,/可用工具 3 项.*约 971 Token/);
  assert.match(box.textContent,/结果未知/);
  assert.match(box.textContent,/失败.*9/);
  assert.match(box.textContent,/项目沙箱.*Python 3.12.9/);
  assert.match(box.textContent,/74 ms/);
  assert.match(box.textContent,/项目包 ffffffff/);
  assert.doesNotMatch(box.textContent,/aaaaaaaaaaaaaaaa/);
});
