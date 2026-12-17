import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";
import { checkedIntegrity } from "./tests/integrity_fixture.mjs";

const [{ManuscriptAndLiteratureWorkspace: Workspace}] = await loadShell("workspaces/manuscript-workspace.js");
const gate = {passed:true, prose:{passed:true}, integrity:checkedIntegrity};

async function panel(t, request) {
  const {box,root,find}=mount(t);
  const passes=[];
  const draw=async (pid="p",cid="a",read=request,key="workspace")=>{
    root.render(h("div",null,h(Workspace,{key,project:{id:pid},session:{id:cid},request:read,writable:true,
      onManuscriptGatePass:value=>passes.push(value)})));
    await tick();
  };
  const button=text=>box.all().find(el=>el.tagName==="BUTTON" && el.textContent===text);
  const input=async (label,value)=>{
    const target=find("aria-label",label);
    target.value=value;
    target.fire("input");
    await tick();
  };
  const submit=()=>find("data-academic-omnibar","true").fire("submit");
  await draw();
  return {box,draw,button,input,submit,passes,find};
}

test("hidden manuscripts retire verification and gallery reads while explicit destinations win on return",async t=>{
  const {root,box,find}=mount(t);
  const calls=[],passes=[],pending=Promise.withResolvers();
  const request=async(op,args,signal)=>{
    calls.push({op,args,signal});
    return op==="lab-resources" ? pending.promise : {items:[]};
  };
  const show=async (active,initialSubSection="",project={id:"p"})=>{
    root.render(h(Workspace,{active,initialSubSection,project,session:{id:"c"},request,writable:true,
      onManuscriptGatePass:v=>passes.push(v)}));
    await tick();
  };
  await show(true,"",null);
  assert.equal(calls.length,0);
  await show(true);
  assert.deepEqual(calls.map(row=>row.args.project),["p","p"]);
  box.all().find(el=>el.tagName==="BUTTON"&&el.textContent==="开始检查").fire("click");
  await show(false);
  assert.equal(calls.length,3);
  assert.ok(calls.every(row=>row.signal.aborted));
  pending.resolve(gate);
  await show(true,"shelf");
  assert.ok(find("data-literature-shelf-panel","true"));
  assert.ok(!passes.includes(true));
});

test("superseded gallery reads cannot overwrite counts or clear the new listing",async t=>{
  const old=Promise.withResolvers(),vectors=Promise.withResolvers(), signals=[];
  const {box,draw}=await panel(t,async(op,args,signal)=>{
    signals.push(signal);
    return op==="vectors"?vectors.promise:old.promise;
  });
  await draw("p","a",async()=>({items:[{id:"new"}]}));
  assert.match(box.textContent,/图表 \(2\)/);
  old.resolve({items:[]});
  vectors.reject(Error("old failure"));
  await tick();
  assert.match(box.textContent,/图表 \(2\)/);
  assert.ok(signals.every(s=>s?.aborted));
});

test("late research data cannot reappear after changing session",async t=>{
  const pending=Promise.withResolvers();
  const {box,draw,input,submit,find}=await panel(t,async op=>op==="lab-resources"?pending.promise:{items:[]});
  await input("学术文献检索词","first");
  submit();
  await draw("p","b");
  pending.resolve({items:[{title:"old title"}]});
  await tick();
  assert.doesNotMatch(box.textContent,/old title/);
  assert.equal(find("aria-label","学术文献检索词").value,"");
});

test("editing the search invalidates a delayed result and a previous export",async t=>{
  const wait=Promise.withResolvers();
  const {box,input,submit,find}=await panel(t,async(op,args)=>{
    if(op!=="lab-resources")return {items:[]};
    return args.args.toolArgs.query==="first"?{items:[{title:"original"}]}:wait.promise;
  });
  await input("学术文献检索词","first");
  submit();
  await tick();
  assert.ok(find("aria-label","导出检索记录"));
  await input("学术文献检索词","second");
  assert.ok(!find("aria-label","导出检索记录"));
  submit();
  await input("学术文献检索词","third");
  wait.resolve({items:[{title:"obsolete"}]});
  await tick();
  assert.doesNotMatch(box.textContent,/original|obsolete/);
});

test("an unmounted manuscript cannot confirm the next project's release",async t=>{
  const pending=Promise.withResolvers();
  const {passes,draw,button}=await panel(t,async op=>op==="lab-resources"?pending.promise:{items:[]});
  button("开始检查").fire("click");
  await draw("other","b",undefined,"new-key");
  pending.resolve(gate);
  await tick();
  assert.ok(!passes.includes(true));
});

test("a failed recheck revokes the previous release decision",async t=>{
  let calls=0;
  const {passes,button}=await panel(t,async op=>{
    if(op!=="lab-resources")return {items:[]};
    if(calls++)throw Error("stale");
    return gate;
  });
  button("开始检查").fire("click");
  await tick();
  assert.equal(passes.at(-1),true);
  button("开始检查").fire("click");
  await tick();
  assert.equal(passes.at(-1),false);
});

test("returning to the same draft does not revive a gate started before switching files",async t=>{
  const pending=Promise.withResolvers();
  const {passes,button,find,input}=await panel(t,async op=>op==="lab-resources"?pending.promise:{items:[]});
  button("开始检查").fire("click");
  find("aria-label","切换定稿核验路径配置").fire("click");
  await tick();
  await input("定稿核验文件路径","other.md");
  await input("定稿核验文件路径","draft.md");
  pending.resolve(gate);
  await tick();
  assert.ok(!passes.includes(true));
});

test("a study read from before changing IDs cannot replace a new design, even after returning",async t=>{
  const pending=Promise.withResolvers();
  const {button,find,input}=await panel(t,async op=>op==="lab-resources"?pending.promise:{items:[]});
  await input("研究记录 ID","first");
  button("读取").fire("click"); await tick();
  await input("研究记录 ID","other"); await input("研究记录 ID","first");
  pending.resolve({revision:1,study:{id:"first",task:"obsolete"}});
  await tick();
  assert.equal(find("aria-label","核心科学问题与任务边界").value,"");
  assert.ok(!find("aria-label","导出已保存的研究记录"));
});

test("switching to DOI mode cancels any old search, without showing its export",async t=>{
  const pending=Promise.withResolvers();
  let signal;
  const {button,box,submit,find,input}=await panel(t,async(op,args,s)=>{
    if(op!=="lab-resources")return {items:[]};
    signal=s;return pending.promise;
  });
  await input("学术文献检索词","old");
  submit(); await tick();
  button("DOI 核验").fire("click"); await tick();
  pending.resolve({items:[{title:"obsolete result"}]});await tick();
  assert.equal(signal.aborted,true);
  assert.doesNotMatch(box.textContent,/obsolete result/);
  assert.ok(!find("aria-label","导出检索记录"));
});

test("invalid or missing searches are not exported as empty successful receipts",async t=>{
  let response;
  const {input,submit,find}=await panel(t,async op=>op==="lab-resources"?response:{items:[]});
  await input("学术文献检索词","trial");
  for(response of [null,{ok:false,error:"API unavailable"},{items:{}},{items:[null]}]){
    submit(); await tick();
    assert.ok(!find("aria-label","导出检索记录"));
    assert.ok(find("role","alert"));
  }
});

test("a DOI success must match the input DOI and use a boolean verdict",async t=>{
  let response;
  const {input,submit,button,box,find}=await panel(t,async op=>op==="lab-resources"?response:{items:[]});
  button("DOI 核验").fire("click");await tick();
  await input("待核验 DOI","https://doi.org/10.1234/Paper");
  for(response of [{verified:true,doi:"10.1234/other"},{verified:"false",doi:"10.1234/paper"}]){
    submit();await tick();
    assert.doesNotMatch(box.textContent,/核验通过/);
    assert.ok(find("role","alert"));
  }
  response={verified:true,doi:"10.1234/paper",metadata:{title:"Verified article"}};
  submit();await tick();
  assert.match(box.textContent,/核验通过 · Verified article/);
});

test("a study follow-up query clears the previous result and binds saves to the loaded revision",async t=>{
  const study={id:"trial",task:"read me"};
  let last;
  const {input,submit,button,box,find}=await panel(t,async(op,args)=>{
    if(op!=="lab-resources")return {items:[]};
    if(args.args.action==="mcp-research")return {items:[{title:"first paper"}]};
    last=args.args.params;
    return {revision:last.action==="save"?4:3,study:last.study||study,matrix:[{followupQuery:"new query"}]};
  });
  await input("学术文献检索词","initial");submit();await tick();
  await input("研究记录 ID","trial");button("读取").fire("click");await tick();
  assert.equal(find("aria-label","核心科学问题与任务边界").value,"read me");
  button("补查原文").fire("click");await tick();
  assert.equal(find("aria-label","学术文献检索词").value,"new query");
  assert.ok(!find("aria-label","导出检索记录"));
  assert.doesNotMatch(box.textContent,/first paper/);
  await input("核心科学问题与任务边界","new content");
  const save=find("aria-label","保存设计版本");
  save.fire("click");save.fire("click");await tick();
  assert.equal(last.expectedRevision,3);
  assert.equal(last.study.task,"new content");
});

test("repeated clicks cannot dispatch duplicate simultaneous release checks",async t=>{
  let calls=0;
  const {button,passes}=await panel(t,async op=>{
    if(op!=="lab-resources")return {items:[]};
    calls++;return gate;
  });
  const start=button("开始检查");
  start.fire("click");start.fire("click");await tick();
  assert.equal(calls,1);assert.equal(passes.at(-1),true);
});

test("review records carry the checked version, then refresh the release decision",async t=>{
  const requests=[];
  const bodyReview={version:"doc1",sources:[{id:"s1",claim:"result",source:{quote:"text"}}],
    decisions:{"claim:s1":{revision:3}},pending:[],passages:[]};
  const {button,input,passes}=await panel(t,async(op,{args})=>{
    if(op!=="lab-resources")return {items:[]};
    requests.push(args);
    return {...gate,bodyReview};
  });
  button("开始检查").fire("click");await tick();
  await input("审阅理由","grounded");
  button("保存来源判断").fire("click");await tick();
  assert.deepEqual(requests.map(r=>r.action),["release-gate","review-release-source","release-gate"]);
  assert.equal(requests[1].base,3);assert.equal(requests[1].version,"doc1");
  assert.equal(requests[1].reason,"grounded");assert.equal(passes.at(-1),true);
});

test("a delayed search for public evidence cannot continue after the study changes",async t=>{
  const pending=Promise.withResolvers(), calls=[];
  const {input,box}=await panel(t,async op=>{
    calls.push(op);
    return op==="public-search"?pending.promise:{items:[]};
  });
  const query=box.all().find(n=>n.attrs.placeholder==="输入研究问题或方法…");
  query.value="study";query.fire("input");await tick();
  box.all().filter(n=>n.tagName==="BUTTON"&&n.textContent==="检索").at(-1).fire("click");
  await input("研究记录 ID","other");
  pending.resolve({id:"old"});await tick();
  assert.ok(calls.includes("public-search"));
  assert.ok(!calls.includes("public-results"));
});
