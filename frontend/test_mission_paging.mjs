import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ MissionAndAutomationsHub: Hub }] = await loadShell("../ui/mission-and-automations.js");
const projects=[{id:"p",title:"课题甲"},{id:"q",title:"课题乙"}];
const subscribeEvents=()=>()=>{};
const permission=(n,p="p")=>({projectId:p,chatId:"session-"+n,id:"perm-"+n,requestId:"req-"+n,
  revision:n,kind:"tool_permission",title:"工具授权 "+n});

function snapshot(all=[],offset=0,extra={}) {
  const limit=50,total=all.length;
  offset=Math.min(offset,Math.max(0,Math.floor((total-1)/limit)*limit));
  return {ok:true,summary:{inboxCount:total},missions:[],inbox:all.slice(offset,offset+limit),
    inboxPage:{offset,total,limit,nextOffset:offset+limit<total?offset+limit:null},
    coverage:{complete:true},...extra};
}

async function hub(t,source,extra={}) {
  const ui=mount(t), summaries=[],calls=[],opened=[];
  const request=async (name,params)=>{
    calls.push({name,...params});
    return await source(params) ?? {ok:true,items:[],recentRuns:[],templates:[{id:"test",title:"本地巡检"}]};
  };
  function render(project=projects[0]) {
    ui.root.render(h(Hub,{project,projects,request,subscribeEvents,onOpenSession:(...args)=>opened.push(args),
      onSummaryChange:(...summary)=>summaries.push(summary),...extra}));
  }
  render();
  await tick();
  return {...ui,calls,summaries,opened,render,
    page:label=>ui.find("aria-label","待办"+label),
    button:label=>ui.box.all().find(n=>n.tagName==="BUTTON" && n.textContent===label)};
}

async function click(button) {
  assert.ok(button,"操作入口应可见");
  button.fire("click");
  await tick();
}

test("total includes all authorizations, pages preserve revisions and can return to the new last page", async t=>{
  const rows=Array.from({length:101},(_,i)=>permission(i+1));
  rows[100]=permission(1000);
  const ui=await hub(t,({op,args})=>{
    if(op==="snapshot")return snapshot(rows,args.inboxOffset);
    if(op==="resolve-inbox")rows.pop();
  });
  assert.ok(ui.button("待办事项101"));
  assert.ok(ui.button("近期任务0"));
  for(let i=1;i<=6;i++) assert.ok(ui.find("data-inbox-resolve","perm-"+i));
  assert.ok(ui.page("首页").disabled && ui.page("上一页").disabled);
  assert.match(ui.box.textContent,/1–50/);
  const stale=ui.find("data-inbox-resolve","perm-1")._sciautoProps.onClick;
  await click(ui.page("下一页"));
  assert.ok(ui.find("data-inbox-resolve","perm-51"));
  stale();await tick();
  assert.equal(ui.calls.filter(c=>c.op==="resolve-inbox").length,0);
  await click(ui.page("上一页"));
  await click(ui.page("末页"));
  assert.ok(ui.page("末页").disabled && ui.page("下一页").disabled);
  await click(ui.find("data-inbox-resolve","perm-1000"));
  const decision=ui.calls.find(c=>c.op==="resolve-inbox");
  assert.equal(decision.args.revision,1000);
  assert.equal(decision.args.requestId,"req-1000");
  assert.equal(decision.args.chatId,"session-1000");
  assert.ok(ui.button("待办事项100"));
  assert.match(ui.box.textContent,/51–100/);
  await click(ui.button("刷新"));
  await click(ui.page("首页"));
  const args=ui.calls.filter(c=>c.op==="snapshot").map(c=>c.args);
  assert.deepEqual(args.map(a=>a.inboxOffset),[0,50,0,100,100,50,0]);
  assert.ok(args.every(a=>a.inboxLimit===50));
  assert.equal(ui.calls.filter(c=>c.op==="list").length,3,"翻页不重复加载定时规则");
  assert.equal(ui.calls.filter(c=>c.op==="templates").length,3,"翻页不重复加载模板");
});

test("a recent task jumps to its own inbox page without issuing a decision",async t=>{
  const rows=Array.from({length:56},(_,i)=>permission(i+1));
  const missions=[{id:"m",projectId:"p",pendingInboxId:"perm-56",pendingInboxOffset:50}];
  const ui=await hub(t,({op,args})=>op==="snapshot"?snapshot(rows,args.inboxOffset,{missions}):undefined,
    {initialSection:"missions"});
  await click(ui.button("查看待办"));
  assert.ok(ui.find("data-inbox-item","perm-56"));
  assert.ok(!ui.find("data-inbox-item","perm-1"));
  assert.deepEqual(ui.calls.slice(3).map(c=>c.op),["snapshot"]);
});

test("legacy lists with inconsistent totals remain reviewable with explicit incomplete coverage",async t=>{
  const ui=await hub(t,({op})=>op==="snapshot"?
    {ok:true,summary:{inboxCount:0},inbox:[permission(4)],missions:[]}:undefined);
  assert.ok(ui.find("data-inbox-resolve","perm-4"));
  assert.ok(ui.button("待办事项≥1"));
  assert.match(ui.find("role","alert").textContent,/待办/);
  const [summary,coverage]=ui.summaries.at(-1);
  assert.equal(coverage.complete,false);
  assert.equal(summary.inboxCount,1);
});

test("unknown jobs only open a session, even when legacy status still says running",async t=>{
  const taskState={status:"unknown",label:"状态待核对"};
  const target={projectId:"q",chatId:"old",taskState};
  const ui=await hub(t,({op})=>op==="snapshot" ? snapshot([
    {...target,id:"un",kind:"unknown_job",title:"旧计算",jobId:"job"}],0,
    {missions:[{...target,id:"job",status:"running",stopId:"job"}]}) : undefined);
  assert.ok(ui.button("运行中0"));
  assert.match(ui.find("data-mission-card","job").textContent,/状态待核对/);
  assert.doesNotMatch(ui.find("data-mission-card","job").textContent,/待命|等待下一步指令/);
  assert.ok(!ui.button("停止运行"));
  assert.ok(!ui.find("data-inbox-resolve","un"));
  assert.doesNotMatch(ui.box.textContent,/unknown_job/);
  await click(ui.button("前往会话"));
  assert.deepEqual(ui.opened,[["q","old"]]);
  assert.equal(ui.calls.length,3);
});

function runningSession() {
  return {id:"session:p:c",kind:"session",projectId:"p",chatId:"c",stopId:"job-A",status:"running",
    taskState:{job:"job-A",status:"running",running:true}};
}

test("a mixed A/B task card and incomplete ownership cannot offer a stop for the newer job",async t=>{
  const base=runningSession();
  const invalid=[
    {...base,stopId:"job-B"}, {...base,taskState:null}, {...base,taskState:{status:"running"}},
    {...base,projectId:""}, {...base,chatId:" "}, {...base,kind:"dag"}, {...base,taskState:undefined},
  ];
  const missions=invalid.map((m,i)=>({...m,id:"card-"+i}));
  missions.push({...base,id:"session:q:c"});
  const ui=await hub(t,({op})=>op==="snapshot"?snapshot([],0,{missions}):undefined);
  assert.ok(ui.find("data-mission-card","card-0"));
  assert.ok(!ui.button("停止运行"));
  assert.equal(ui.calls.filter(c=>c.name==="stop-turn").length,0);
});

test("a click rechecks the rendered project, chat and job even if a live card changes in place",async t=>{
  const row=runningSession();
  const ui=await hub(t,({op})=>op==="snapshot"?snapshot([],0,{missions:[row]}):op?undefined:{requested:true});
  const stop=ui.button("停止运行")._sciautoProps.onClick;
  const issued=()=>ui.calls.filter(c=>c.name==="stop-turn").map(c=>[c.project,c.chat,c.job]);
  row.stopId="job-B";
  await stop();
  row.taskState.job="job-B";
  await stop();
  Object.assign(row,runningSession(),{chatId:"another"});
  await stop();
  Object.assign(row,runningSession(),{projectId:"other"});
  await stop();
  assert.deepEqual(issued(),[]);
  Object.assign(row,runningSession());
  await click(ui.button("停止运行"));
  assert.deepEqual(issued(),[["p","c","job-A"]]);
});

test("running includes all projects beyond the recent queue, without treating unknown jobs as running",async t=>{
  const recent=Array.from({length:20},(_,i)=>({id:"queued-"+i,status:"queued"}));
  const active=Array.from({length:21},(_,i)=>({id:"active-"+i,status:"running",projectId:"q",chatId:"chat-"+i}));
  const ui=await hub(t,({op,args})=>{
    if(op!=="snapshot")return;
    const summary={inboxCount:0,activeCount:21,missionCount:20,allMissionCount:41};
    if(args.missionFilter!=="running")return snapshot([],0,{summary,missions:recent});
    const start=args.missionOffset;
    return snapshot([],0,{summary,missions:active.slice(start,start+20),
      missionPage:{filter:"running",offset:start,limit:20,total:21,nextOffset:start===0?20:null}});
  });
  assert.ok(ui.button("近期任务20"));
  await click(ui.button("运行中21"));
  assert.ok(ui.find("data-mission-card","active-19"));
  assert.ok(!ui.find("data-mission-card","queued-1"));
  await click(ui.find("aria-label","运行任务下一页"));
  assert.ok(ui.find("data-mission-card","active-20"));
  await click(ui.button("打开会话"));
  assert.deepEqual(ui.opened,[["q","chat-20"]]);
  await click(ui.button("刷新"));
  assert.ok(ui.find("data-mission-card","active-20"));
  await click(ui.button("查看近期任务"));
  assert.ok(ui.find("data-mission-card","queued-19"));
  assert.ok(!ui.find("data-mission-card","active-20"));
  assert.deepEqual(ui.calls.filter(c=>c.op==="snapshot").map(c=>c.args.missionOffset),[undefined,0,20,20,undefined]);
});

test("an archived request is visible but cannot silently open or restore a session",async t=>{
  const row={...permission(7,"archived-project"),archived:true,projectArchived:true};
  const ui=await hub(t,({op})=>op==="snapshot"?snapshot([row],0,{missions:[{...row,status:"running"}]}):undefined);
  assert.match(ui.find("data-inbox-item","perm-7").textContent,/课题已归档.*取消归档/);
  assert.match(ui.find("data-mission-card","perm-7").textContent,/课题已归档.*取消归档/);
  assert.ok(!ui.button("打开会话") && !ui.button("前往会话"));
  assert.ok(ui.find("data-inbox-resolve","perm-7"));
  assert.deepEqual(ui.opened,[]);
  assert.equal(ui.calls.length,3);
});

test("switching views during first load cannot strand the automation panels",async t=>{
  const first=Promise.withResolvers();
  let reads=0;
  const ui=await hub(t,({op,args})=>{
    if(op!=="snapshot")return;
    if(++reads===1)return first.promise;
    return snapshot([],0,args.missionFilter==="running"?{
      summary:{inboxCount:0,allMissionCount:0,missionCount:0,activeCount:0},
      missionPage:{filter:"running",offset:0,limit:20,total:0,nextOffset:null},
    }:{});
  });
  await click(ui.button("运行中—"));
  first.resolve(snapshot([permission(3)]));await tick();
  await click(ui.button("定时规则0") || ui.button("定时规则—"));
  assert.ok(ui.find("data-automations-panel","true"));
  assert.ok(ui.button("待办事项0"));
});

test("partial coverage and missing sources are distinct from an empty, complete inbox",async t=>{
  const coverage={complete:false,unavailableProjects:2,unavailableSources:["会话"]};
  let mode="partial";
  const ui=await hub(t,({op})=>{
    if(op!=="snapshot")return;
    if(mode==="offline")throw Error("服务不可达");
    return snapshot([],0,mode==="partial"?{coverage}:{});
  });
  assert.match(ui.find("role","alert").textContent,/2.*课题/);
  assert.doesNotMatch(ui.box.textContent,/已清空|没有正在运行/);
  assert.ok(!ui.button("待办事项0"));
  assert.deepEqual(ui.summaries.at(-1),[{inboxCount:0},coverage]);
  assert.ok(ui.find("data-automations-panel","true"));
  mode="offline";
  await click(ui.button("重试"));
  assert.match(ui.find("role","alert").textContent,/服务不可达/);
  assert.ok(ui.find("data-automations-panel","true"));
  assert.deepEqual(ui.summaries.at(-1),[null,null]);
  mode="ok";
  await click(ui.button("重试"));
  assert.ok(ui.button("待办事项0"));
  assert.ok(!ui.find("role","alert"));
});

test("a patrol outage does not suppress actionable inbox entries or advertise normal service",async t=>{
  let mode="list";
  const ui=await hub(t,({op})=>{
    if(op===mode)throw Error("巡检读取中断");
    if(op==="snapshot")return snapshot([permission(6)]);
  });
  assert.ok(ui.find("data-inbox-resolve","perm-6"));
  assert.ok(ui.button("定时规则—"));
  assert.match(ui.find("role","alert").textContent,/巡检读取中断/);
  mode="templates";
  await click(ui.button("重试"));
  assert.ok(ui.find("data-automations-panel","true"));
  assert.ok(!ui.find("aria-label","自动化规则标题"));
  await click(ui.find("data-inbox-resolve","perm-6"));
  assert.equal(ui.calls.filter(c=>c.op==="resolve-inbox").length,1);
});

test("unreliable pagination metadata never becomes an empty inbox or a valid summary",async t=>{
  const ui=await hub(t,({op})=>op==="snapshot"?snapshot([],0,{summary:{inboxCount:6}}):undefined);
  assert.match(ui.find("role","alert").textContent,/待办/);
  assert.doesNotMatch(ui.box.textContent,/已清空/);
  assert.deepEqual(ui.summaries.at(-1),[null,null]);
});

test("a filtered reply cannot display or authorize another project's item",async t=>{
  const ui=await hub(t,({op})=>op==="snapshot"?snapshot([permission(11,"q")]):undefined);
  const scope=ui.find("aria-label","按课题筛选总控范围");
  scope.value="p";scope.fire("change");await tick();
  assert.ok(!ui.find("data-inbox-resolve","perm-11"));
  assert.match(ui.find("role","alert").textContent,/范围/);
  assert.equal(ui.summaries.length,1,"筛选统计不可覆盖全局统计");
});

test("malformed records leave their own area unavailable without hiding the other area",async t=>{
  let broken="snapshot";
  const ui=await hub(t,({op})=>{
    if(op==="snapshot")return snapshot(broken==="snapshot"?[null]:[permission(1)]);
    if(op===broken)return {ok:true,items:[null]};
  });
  assert.ok(ui.button("待办事项—"));
  assert.ok(ui.find("data-automations-panel","true"));
  broken="list";
  await click(ui.button("重试"));
  assert.ok(ui.find("data-inbox-resolve","perm-1"));
  assert.ok(ui.button("定时规则—"));
});

test("open shell can inspect the selected project on demand even if its inbox is down",async t=>{
  const [{MissionAutomationsWorkspace}]=await loadShell("workspaces/mission-automations-workspace.js");
  const {root,find}=mount(t),checked=[];
  const request=async (name,payload)=>{
    if(name==="health")checked.push(payload.project);
    throw Error("服务未连接");
  };
  root.render(h(MissionAutomationsWorkspace,{project:projects[0],projects,request}));
  await tick();
  const scope=find("aria-label","按课题筛选总控范围");
  scope.value="q";scope.fire("change");await tick();
  assert.deepEqual(checked,[]);
  await click(find("data-health-action","open"));
  assert.deepEqual(checked,["q"]);
  assert.ok(find("aria-label","工作台健康检查"));
  await click(find("data-health-action","close"));
  assert.ok(!find("aria-label","工作台健康检查"));
});

test("switching project invalidates page reads and resets the filter and offset",async t=>{
  const page=Promise.withResolvers(),rows=Array.from({length:60},(_,i)=>permission(i));
  const ui=await hub(t,({project,op,args})=>{
    if(op!=="snapshot")return;
    if(args.inboxOffset)return page.promise;
    return snapshot(project==="q"?[permission(99,"q")]:rows);
  });
  const scope=ui.find("aria-label","按课题筛选总控范围");
  scope.value="p";scope.fire("change");await tick();
  await click(ui.page("下一页"));
  ui.render(projects[1]);await tick();
  page.resolve(snapshot(rows,50));await tick();
  assert.ok(ui.find("data-inbox-item","perm-99"));
  const last=ui.calls.filter(c=>c.op==="snapshot").at(-1);
  assert.equal(last.project,"q");
  assert.equal(last.args.inboxOffset,0);
  assert.equal(last.args.projectFilter,"");
  assert.equal(ui.summaries.at(-1)[0].inboxCount,1);
});

test("a late decision cannot reopen the old session, refresh its former scope or unlock a new decision",async t=>{
  const old=Promise.withResolvers(),current=Promise.withResolvers();
  const ui=await hub(t,({project,op})=>{
    if(op==="snapshot")return snapshot([permission(project==="p"?1:2,project)]);
    if(op==="resolve-inbox")return project==="p"?old.promise:current.promise;
  });
  await click(ui.find("data-inbox-resolve","perm-1"));
  ui.render(projects[1]);await tick();
  assert.ok(!ui.find("data-inbox-resolve","perm-2").disabled);
  await click(ui.find("data-inbox-resolve","perm-2"));
  old.resolve({ok:true,targetChatId:"old"});await tick();
  assert.deepEqual(ui.opened,[]);
  assert.ok(ui.find("data-inbox-resolve","perm-2").disabled);
  assert.deepEqual(ui.calls.filter(c=>c.op==="snapshot").map(c=>c.project),["p","q"]);
  current.resolve({ok:true,targetChatId:"new"});await tick();
  assert.deepEqual(ui.opened,[["q","new"]]);
});
