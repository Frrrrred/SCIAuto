import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ MissionAndAutomationsHub }] = await loadShell("../ui/mission-and-automations.js");
const citation = "manuscript_citation_check";
const rule = { id:"rule", projectId:"p", title:"核对引文", enabled:true, template:citation };
const run = { id:"run", projectId:"p", automationId:rule.id, title:rule.title };

async function panel(t, {item=rule, runs=[], respond}={}) {
  const ui = mount(t), calls = [];
  const request = async (_, payload) => {
    const {op,args} = payload;
    calls.push(payload);
    if (op==="read-receipt") return respond ? respond(payload) :
      {ok:true, run:runs.find(r=>r.id===args.runId), markdown:"测试报告"};
    if (["create","update","run-now","stop-run","toggle","delete"].includes(op)) return respond(payload);
    return {ok:true,summary:{},inbox:[],missions:[],items:[item],recentRuns:runs,
      templates:[{id:citation,title:"手稿引文巡检"}]};
  };
  let event;
  const subscribeEvents = (_,fn)=>{ event=fn;return ()=>{}; };
  const render = id=>ui.root.render(h(MissionAndAutomationsHub, {
    project:{id,title:"工程 "+id},request,initialSection:"automations",subscribeEvents,
  }));
  render("p");
  await tick();
  const toggle = ()=>ui.find("aria-label","允许在线核验引文");
  const check = async checked=>{toggle().fire("input",{target:{checked}}); await tick();};
  const submit = async ()=>{ui.box.all().find(el=>el.tagName==="FORM").fire("submit"); await tick();};
  return {...ui,render,check,toggle,submit,calls,notify:()=>event({topic:"automations"})};
}

test("citation checks default to local, send explicit permission only for this project and reset on creation", async t=>{
  const respond = ({args})=>({ok:true,automation:{...rule,...args}});
  const v = await panel(t,{respond});
  assert.ok(v.toggle());
  assert.match(v.box.textContent,/OpenAlex/);
  assert.match(v.box.textContent,/DOI.*题名/);
  await v.submit();
  await v.check(true);
  await v.submit();
  await v.submit();
  await v.check(true);
  v.render("q");
  await tick();
  await v.submit();
  assert.deepEqual(v.calls.filter(c=>c.op==="create").map(c=>[c.project,c.args.params.onlineVerify]),
    [["p",false],["p",true],["p",false],["q",false]]);
});

test("editing can revoke online permission and a mismatched receipt cannot report success",async t=>{
  const item={...rule,params:{onlineVerify:true,manuscriptPath:"draft.tex"}};
  const v=await panel(t,{item,respond:()=>({ok:true,automation:item})});
  v.find("data-automation-edit","rule").fire("click");
  await tick();
  assert.ok(v.toggle());
  await v.check(false);
  await v.submit();
  assert.equal(v.calls.find(c=>c.op==="update").args.params.onlineVerify,false);
  assert.ok(v.find("data-automation-edit-form","rule"));
  assert.match(v.box.textContent,/回执不匹配/);
  assert.doesNotMatch(v.box.textContent,/已保存巡检规则/);
});

test("incomplete scans, failed queries and confirmed empty results remain distinct in receipts",async t=>{
  const coverage={candidateCount:25,checkedCount:24,uncheckedCount:1,complete:false,
    unchecked:[{path:"实验 25.tex",reason:"文件不可读"}]};
  const runs=[{...run,status:"attention",metrics:{coverage}},
    {...run,id:"fail",status:"error",metrics:{lookupStatus:"failed",retryAt:1893456000}},
    {...run,id:"empty",status:"ok",metrics:{lookupStatus:"no_result"}}];
  const v=await panel(t,{runs});
  const row=id=>v.find("data-automation-run-receipt",id).textContent;
  assert.match(row("run"),/部分.*24\s*\/\s*25.*未检查 1/);
  assert.match(row("fail"),/查询失败.*重试/);
  assert.match(row("empty"),/未命中/);
  v.find("data-automation-view-receipt","run").fire("click");
  await tick();
  assert.match(v.find("data-automation-receipt-drawer","true").textContent,/实验 25.tex.*文件不可读/);
});

for (const [artifactStatus,label,visible] of [
  ["changed",/报告已改变/,false],["missing",/报告不可用/,false],
  ["unverified",/历史报告未校验/,true],["verified",/报告摘要一致/,true],
  [undefined,/历史报告未校验/,true],["none",/报告正文为空/,false],
]) test("receipt artifact version and visibility "+artifactStatus,async t=>{
  const current={...run,status:"ok"};
  const v=await panel(t,{runs:[current],respond:()=>({ok:true,run:current,artifactStatus,markdown:"需验证的正文"})});
  v.find("data-automation-view-receipt","run").fire("click");
  await tick();
  const text=v.find("data-automation-receipt-drawer","true").textContent;
  assert.match(text,label);
  assert.equal(text.includes("需验证的正文"),visible);
});

test("a long manual run can be stopped through its live project receipt without repeating the run",async t=>{
  const pending=Promise.withResolvers(),runs=[];
  const respond=({op})=>op==="run-now" ? pending.promise :
    {ok:true,run:runs[0]={...run,status:"stopping",canStop:false}};
  const v=await panel(t,{runs,respond});
  v.find("data-automation-run-now","rule").fire("click");
  runs.push({...run,status:"running",canStop:true});
  v.notify();
  await tick(210);
  const stop=v.find("data-automation-stop","run");
  assert.ok(stop && !stop.disabled);
  stop.fire("click");
  stop.fire("click");
  await tick();
  assert.deepEqual(v.calls.filter(c=>c.op==="stop-run"),[{project:"p",op:"stop-run",args:{runId:"run"}}]);
  assert.match(v.box.textContent,/正在停止/);
  runs[0]={...run,status:"cancelled"};
  pending.resolve({ok:true,run:runs[0]});
  await tick();
  assert.match(v.box.textContent,/已取消/);
  assert.doesNotMatch(v.box.textContent,/未收到当前规则/);
  assert.equal(v.calls.filter(c=>c.op==="run-now").length,1);
});

test("page through incomplete bibliography coverage without truncating totals or changing report scope",async t=>{
  const metrics={citationAuditVersion:3,citationTiers:{external_verified:["one"]},
    citationTierCounts:{external_verified:71},lookupFailureCount:61,noResultCount:58,
    bibCoverage:{candidateCount:53,checkedCount:2,uncheckedCount:51,complete:false,excludedDirectoryCount:1}};
  const calls=[];
  const respond=({project, args})=>{
    const offset=args.offset||0;
    calls.push([project,args.runId,offset]);
    return {ok:true,run:{...run,status:"attention",metrics:{...metrics,
      bibCoverage:{...metrics.bibCoverage,unchecked:[{path:"sources"+(offset+1)+".bib",reason:"无法打开"}],
        excludedDirectories:offset?[]:[{path:"external",reason:"受保护目录"}]},
      detailPage:{offset,limit:50,total:51,nextOffset:offset?null:50}}},markdown:"部分覆盖"};
  };
  const v=await panel(t,{runs:[{...run,status:"attention",metrics}],respond});
  v.find("data-automation-view-receipt","run").fire("click");
  await tick();
  const text=()=>v.find("data-automation-receipt-drawer","true").textContent;
  assert.match(text(),/文献库.*2\/53.*未检查 51/);
  assert.match(text(),/external.*受保护目录/);
  assert.match(text(),/查询失败 61.*未命中 58/);
  assert.match(text(),/已核对题名与年份：71/);
  for(const dir of ["next","previous"]){
    v.find("data-receipt-page",dir).fire("click");
    await tick();
    assert.match(text(),dir==="next"?/sources51.bib/:/sources1.bib/);
  }
  assert.deepEqual(calls,[["p","run",0],["p","run",50],["p","run",0]]);
});

test("a mismatched project can never acknowledge a stopped run",async t=>{
  const runs=[{...run,status:"running",canStop:true}];
  const v=await panel(t,{runs,respond:()=>({ok:true,run:{...run,status:"cancelled",projectId:"elsewhere"}})});
  v.find("data-automation-stop","run").fire("click");
  await tick();
  assert.match(v.box.textContent,/未收到本次巡检的停止确认/);
  assert.doesNotMatch(v.box.textContent,/已取消/);
});

for (const [template,permission] of [[citation,false],["literature_watch",true]]) {
  test("manual execution binds visible consent to the displayed version of "+template,async t=>{
    const item={...rule,template,updatedAt:7.25,params:{query:"diffraction"}};
    const v=await panel(t,{item,respond:()=>({ok:true,run:{...run,status:"ok"}})});
    v.find("data-automation-run-now","rule").fire("click");
    await tick();
    const req=v.calls.find(c=>c.op==="run-now");
    assert.deepEqual(req.args,{id:"rule",expectedOnlineVerify:permission,expectedUpdatedAt:7.25});
    if (permission) assert.match(v.find("data-automation-card","rule").textContent,/OpenAlex.*diffraction/);
  });
}

test("a refresh cannot silently move permission to a new manuscript",async t=>{
  const item={...rule,updatedAt:12.5,params:{manuscriptPath:"v1.tex"}};
  const v=await panel(t,{item,respond:()=>{throw Error("规则已更新，请重新核对");}});
  v.find("data-automation-edit","rule").fire("click");
  await tick();
  assert.match(v.find("data-automation-edit-form","rule").textContent,/v1\.tex/);
  await v.check(true);
  await v.submit();
  assert.deepEqual(v.calls.find(c=>c.op==="update").args,
    {id:"rule",title:"核对引文",params:{onlineVerify:true},expectedUpdatedAt:12.5});
  assert.match(v.box.textContent,/规则已更新/);
});

test("re-enabling a rule and deleting it both bind the reviewed revision",async t=>{
  const item={...rule,updatedAt:9.75,enabled:false};
  const v=await panel(t,{item,respond:()=>({ok:true,automation:{...item,enabled:true}})});
  const click=async text=>{v.box.all().find(n=>n.tagName==="BUTTON" && n.textContent===text).fire("click");await tick();};
  await click("启用");
  v.find("aria-label","删除规则 核对引文").fire("click");
  await tick();
  await click("确认删除");
  assert.deepEqual(v.calls.filter(c=>["toggle","delete"].includes(c.op)).map(c=>c.args.expectedUpdatedAt),[9.75,9.75]);
});

for(const delayed of [false,true]) test("revoked project receipts disappear and late responses stay hidden "+delayed,async t=>{
  const current={...run,status:"attention"}, runs=[current];
  const pending=Promise.withResolvers();
  const v=await panel(t,{runs,respond:()=>pending.promise});
  const finish=async ()=>{pending.resolve({ok:true,run:current,markdown:"仅限原先授权"});await tick();};
  v.find("data-automation-view-receipt","run").fire("click");
  if (!delayed) {
    await finish();
    assert.match(v.box.textContent,/仅限原先授权/);
  }
  runs.length=0;
  v.notify();
  await tick(210);
  if (delayed) await finish();
  assert.doesNotMatch(v.box.textContent,/仅限原先授权/);
});
