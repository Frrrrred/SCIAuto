import test from "node:test";
import assert from "node:assert/strict";
import {h, loadShell, mount, tick} from "./tests/shell_dom.mjs";

const [{ManuscriptAndLiteratureWorkspace:Workspace}] = await loadShell("workspaces/manuscript-workspace.js");
const doi="10.1371/example", key="search-1", edition="edition-1";
const work={doi,title:"Sample",status:"纳入",edition};
const record={id:key,question:"trial",terms:"trial",works:[work],coverage:{searchId:key,status:"partial",attempts:[{source:"Index",state:"partial"}]}};
const hit={number:2,section:"Methods",page:3,doi,edition,anchor:"anchor",text:"Our cohorts differ."};
const note={id:"note",query:key,status:"原文支持",claim:hit.text,note:"",passage:hit};
const receipts={total:1,hits:[hit]};

async function open(t,replies={},writable=true){
  const {root,box,find}=mount(t),calls=[];
  const routes={
    "public-search":()=>record,"public-results":()=>({current:record}),
    "public-passages":()=>receipts,"public-cite":()=>note,"public-reopen":()=>note,
    ...replies
  };
  async function request(op,args,signal) {
    calls.push({op,args,signal});
    return routes[op]?routes[op](args):{items:[]};
  }
  root.render(h(Workspace,{request,writable,project:{id:"p"},session:{id:"chat"}}));
  await tick();
  const action=name=>box.all().filter(n=>n.tagName==="BUTTON"&&n.textContent===name).at(-1);
  const click=async name=>{action(name).fire("click");await tick();};
  const type=async (field,value)=>{
    const input=find("placeholder",field)||find("aria-label",field);
    input.value=value;
    input.fire(input.tagName==="BUTTON"?"change":"input");
    await tick();
  };
  const select=async()=>{await click("已保存检索");await type("选择近邻",doi);};
  const lookup=async()=>{await select();await type("样本量、指标或设置…","cohorts");await click("定位段落");};
  return {box,find,click,type,select,lookup,action,calls:op=>calls.filter(c=>c.op===op)};
}

test("the search response is already a complete record and changing terms retires it",async t=>{
  const ui=await open(t);
  await ui.type("输入研究问题或方法…","trial");await ui.click("检索");
  assert.match(ui.box.textContent,/Index.*partial/);
  assert.equal(ui.calls("public-results").length,0);
  await ui.type("输入研究问题或方法…","new topic");
  assert.ok(!ui.find("aria-label","选择近邻"));
});

test("missing or inconsistent search identities never load the most recent unrelated query",async t=>{
  let result;
  const ui=await open(t,{"public-search":()=>result});
  await ui.type("输入研究问题或方法…","trial");
  for(result of [{},{...record,question:"unrelated"},{...record,coverage:{searchId:"elsewhere"}}]){
    await ui.click("检索");
    assert.ok(ui.find("role","alert"));
    assert.equal(ui.calls("public-results").length,0);
    assert.ok(!ui.find("aria-label","选择近邻"));
  }
});

test("changing a passage term clears previous hits and a failed lookup leaves none",async t=>{
  let response=receipts;
  const ui=await open(t,{"public-passages":()=>response});
  await ui.lookup();
  assert.ok(ui.action("加入设计卡"));
  await ui.type("样本量、指标或设置…","other");
  assert.ok(!ui.action("加入设计卡"));
  response={hits:[{...hit,edition:"other"}],total:1};
  await ui.click("定位段落");
  assert.ok(!ui.action("加入设计卡"));
  assert.ok(ui.find("role","alert"));
});

test("a PDF-only selection reports its limits instead of trying an XML request",async t=>{
  const ui=await open(t,{
    "public-results":()=>({current:{...record,works:[{...work,edition:null,status:"待筛选"}]}}),
    "public-screen":({reason})=>({doi,query:key,reason,status:"纳入",edition:null,paperKey:"doi:"+doi})
  });
  await ui.select();await ui.type("引用目的…","verify");
  await ui.click("纳入文献");await ui.type("样本量、指标或设置…","cohorts");
  assert.match(ui.box.textContent,/PDF/);
  assert.ok(ui.action("定位段落").disabled);
  assert.equal(ui.calls("public-passages").length,0);
});

test("screening validates the selected work then enables passage lookup",async t=>{
  let selected="wrong";
  const ui=await open(t,{
    "public-results":()=>({current:{...record,works:[{...work,edition:null,status:"待筛选"}]}}),
    "public-screen":({reason})=>({doi:selected,query:key,reason,status:"纳入",edition})
  });
  await ui.select();await ui.type("引用目的…","testing");await ui.type("样本量、指标或设置…","cohorts");
  await ui.click("纳入文献");
  assert.ok(ui.find("role","alert"));
  assert.ok(ui.action("定位段落").disabled);
  selected=doi;await ui.click("纳入文献");await ui.click("定位段落");
  assert.ok(ui.action("加入设计卡"));
});

test("unlocated passages are readable but cannot be used as page evidence",async t=>{
  const ui=await open(t,{"public-passages":()=>({total:71,hits:[{...hit,page:null}]})});
  await ui.lookup();
  assert.match(ui.box.textContent,/71/);
  assert.match(ui.box.textContent,/Our cohorts/);
  assert.ok(ui.action("加入设计卡").disabled);
  assert.equal(ui.calls("public-cite").length,0);
});

test("reopening must confirm the query, verdict, paragraph, page, note and exact edition",async t=>{
  let reopened;
  const ui=await open(t,{"public-reopen":()=>reopened});
  await ui.lookup();
  for(const diff of [{status:"证据不足"},{id:"other"},{query:"changed"},{claim:"changed"},
      ...[{page:4},{section:"Results"},{number:3},{edition:"other"},{doi:"other"},{anchor:"other"},{text:"changed"}]
        .map(p=>({passage:{...hit,...p}}))]){
    reopened={...note,...diff};await ui.click("加入设计卡");
    assert.doesNotMatch(ui.box.textContent,/近邻: Sample/);
    assert.ok(ui.find("role","alert"));
  }
  reopened=note;await ui.click("加入设计卡");
  assert.match(ui.box.textContent,/近邻: Sample/);
  assert.deepEqual(ui.calls("public-cite")[0].args,{project:"p",chat:"chat",key,doi,n:2,token:hit.anchor,claim:hit.text,note:""});
});

test("an invalid citation receipt never triggers a follow-up read",async t=>{
  const ui=await open(t,{"public-cite":()=>({...note,query:"wrong"})});
  await ui.lookup();await ui.click("加入设计卡");
  assert.equal(ui.calls("public-reopen").length,0);
  assert.ok(ui.find("role","alert"));
});

test("read-only viewers can inspect verified passages without mutating records",async t=>{
  const ui=await open(t,{},false);
  await ui.lookup();
  assert.ok(ui.action("加入设计卡").disabled);
  assert.ok(ui.action("纳入文献").disabled);
  assert.match(ui.box.textContent,/第 3 页/);
});

test("a lost search reply retries with its original intent without duplicating the saved query",async t=>{
  let lost=true;
  const ui=await open(t,{"public-search":()=>{if(lost)throw Error("disconnect");return record;}});
  await ui.type("输入研究问题或方法…","trial");await ui.click("检索");
  assert.ok(ui.find("role","alert"));lost=false;await ui.click("检索");
  const [first,second]=ui.calls("public-search");
  assert.deepEqual(first.args,second.args);
  assert.ok(ui.find("aria-label","选择近邻"));
});

test("a confirmed screening remains usable after selecting another work and returning",async t=>{
  const ui=await open(t,{
    "public-results":()=>({current:{...record,works:[{...work,edition:null,status:"待筛选"}]}}),
    "public-screen":({reason})=>({doi,query:key,reason,status:"纳入",edition})
  });
  await ui.select();await ui.type("引用目的…","testing");await ui.click("纳入文献");
  await ui.type("选择近邻","");await ui.type("选择近邻",doi);
  await ui.type("样本量、指标或设置…","cohorts");
  assert.equal(Boolean(ui.action("定位段落").disabled),false);
});

test("an empty saved record and an empty set of matches are explicit",async t=>{
  let latest=null;
  const ui=await open(t,{"public-results":()=>({current:latest}),"public-passages":()=>({hits:[],total:0})});
  await ui.click("已保存检索");
  assert.match(ui.box.textContent,/暂无已保存检索/);
  latest=record;await ui.lookup();
  assert.match(ui.box.textContent,/匹配 0 段/);
  assert.ok(!ui.action("加入设计卡"));
});
