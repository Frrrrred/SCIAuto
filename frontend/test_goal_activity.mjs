import test from "node:test";
import assert from "node:assert/strict";
import { dispatchWorkbenchPrompt, revealPendingDraft } from "./open_shell/api/turn-submit.js";
import { createDraftStore, draftKey } from "./open_shell/store/draft-store.js";
import { createWorkbenchStore } from "./open_shell/store/workbench-store.js";
import { h, loadShell, mount } from "./tests/shell_dom.mjs";

function start(text, chat="c", extra={}, overrides={}) {
  const draftStore=createDraftStore(), store=createWorkbenchStore();
  const reply=Promise.withResolvers(), refresh=Promise.withResolvers(), loading=Promise.withResolvers();
  const session=chat ? {id:chat,project:"p",model:"m",messages:[],...extra} : null;
  draftStore.setDraft("p",chat,text);
  const calls=[];
  const load=()=>{loading.resolve();return refresh.promise;};
  const pending=dispatchWorkbenchPrompt({
    curPid:"p",curCid:chat,rawText:text,overrideText:null,agentMode:"single",draftStore,store,session,
    catalog:{version:"v",recommended:"m",items:[{id:"m"}]},stagedFiles:[],setStagedFiles(){},
    req(action,body){calls.push({action,body});return reply.promise;},followProject:load,loadSession:load,...overrides,
  });
  return {pending,reply,refresh,loading:loading.promise,calls,session,store,
    entry:()=>store.getSnapshot().outgoing?.[draftKey("p",chat)],
    draft:(id=chat)=>draftStore.getDraft("p",id),edit:value=>draftStore.setDraft("p",chat,value)};
}

for(const chat of ["","c"]) test("goal is echoed before transport resolves, accepted only after receipt in "+(chat?"chat":"home"),async t=>{
  const v=start("/goal 核对方法",chat);
  const sent=v.entry();
  assert.equal(sent?.kind,"goal");
  assert.equal(sent.prompt,"/goal 核对方法");
  assert.equal(sent.accepted,undefined);
  assert.equal(v.calls[0].action,chat?"start-goal":"start-home-turn");
  const show=await echo(t);
  assert.match(show(sent,v.session),/核对方法.*正在提交目标/);
  assert.equal(show(sent,v.session,"other"),"");
  assert.equal(show(sent,{project:"p",id:"other"}),"");
  v.reply.resolve({project:"p",id:chat?"goal":"created",status:chat?"accepted":"running"});
  await v.loading;
  assert.match(show(v.entry(),v.session),/目标已受理/);
  if(chat) assert.equal(show(v.entry(),{...v.session,goals:[{id:"goal"}]}),"");
  v.refresh.resolve();
  await v.pending;
  assert.equal(v.entry(),undefined);
  assert.equal(v.draft(),"");
});

test("pending draft is hidden but recoverable without ever replacing a user's later edits",async()=>{
  for(const chat of ["","c"]){
    const v=start("同一问题",chat);
    assert.equal(v.entry().hideDraft,true);
    assert.equal(v.draft(),"同一问题");
    v.reply.reject(Error("offline"));
    await v.pending;
    assert.equal(v.entry(),undefined);
    assert.equal(v.draft(),"同一问题");
    const edited=start("同一问题",chat);
    edited.edit("下一个问题");
    assert.equal(edited.entry().hideDraft,false);
    edited.edit("同一问题");
    assert.equal(edited.entry().hideDraft,false);
    edited.reply.resolve({project:"p",status:"done",id:"new"});
    edited.refresh.resolve();
    await edited.pending;
    assert.equal(edited.draft(chat||"new"),"同一问题");
    const override=start("其他草稿",chat,{}, {rawText:"快捷操作",overrideText:"快捷操作"});
    assert.ok(!override.entry()?.hideDraft);
    override.reply.reject(Error("offline"));
    await override.pending;
    assert.equal(override.draft(),"其他草稿");
  }
});

async function echo(t){
  const [{SpecialTurnEcho}]=await loadShell("components/goal-activity.js");
  const {root,box}=mount(t);
  return (outgoing,session,project="p")=>{
    root.render(h(SpecialTurnEcho,{outgoing,session,project}));
    return box.textContent;
  };
}

test("pasting the same text into the cleared composer preserves that new draft on success",async()=>{
  const v=start("再核对一遍");
  revealPendingDraft(v.store,draftKey("p","other"));
  assert.equal(v.entry().hideDraft,true);
  revealPendingDraft(v.store,draftKey("p","c"));
  v.edit("再核对一遍");
  assert.equal(v.entry().hideDraft,false);
  v.reply.resolve({id:"c",status:"done"});
  v.refresh.resolve();
  await v.pending;
  assert.equal(v.draft(),"再核对一遍");
});

test("an unconfirmed team goal does not claim success or discard the user's next draft",async t=>{
  const v=start("核对图表","c",{}, {agentMode:"multi"});
  const show=await echo(t);
  assert.match(show(v.entry(),v.session),/核对图表.*正在提交目标/);
  v.edit("后续只检查统计方法");
  v.reply.resolve({id:"g",status:"accepted",project:"elsewhere"});
  await v.pending;
  assert.equal(v.entry(),undefined);
  assert.equal(v.draft(),"后续只检查统计方法");
  assert.match(v.store.getSnapshot().errorBanner,/回执/);
  assert.equal(v.calls.length,1);
});

test("supplement remains visible with live output and advances only on the right job's receipt",async t=>{
  const v=start("补充检查图例","c",{stopId:"j",active:"sent",preview:{text:"第一段"}});
  assert.equal(v.entry()?.kind,"supplement");
  const show=await echo(t);
  assert.match(show(v.entry(),v.session),/补充检查图例.*正在提交补充要求/);
  const note={job:"j",text:"补充检查图例",intent:v.calls[0].body.intent,state:"waiting"};
  v.reply.resolve({supplements:[note]});
  await v.loading;
  assert.match(show(v.entry(),v.session),/补充要求已受理/);
  const session={...v.session,supplements:[note,{...note,job:"bad",text:"wrong job"}]};
  assert.equal(show(v.entry(),session).split(note.text).length,2);
  assert.doesNotMatch(show(v.entry(),session),/wrong job/);
  assert.equal(show(v.entry(),session,"other"),"");
  v.refresh.resolve();
  await v.pending;
  assert.match(show(v.entry(),session),/等待下一次模型请求/);
  note.state="bound";
  assert.match(show(v.entry(),session),/已绑定模型请求/);
  assert.equal(show(v.entry(),{...session,stopId:"new",supplements:[note]}),"");
  note.state="unused";
  assert.match(show(null,{...session,active:null,stopId:null,messages:[{turn:"j"}]}),/未使用/);
  note.state="withdrawn";
  assert.match(show(null,session),/已撤回/);
  assert.doesNotMatch(show(null,session),/补充检查图例/);
});

test("goal activity shows committed stages, ignoring private details, unrecognized events and untrusted fields",async t=>{
  const [{GoalActivity}]=await loadShell("components/goal-activity.js");
  const {root,box}=mount(t);
  const events=["开始","请求","模型返回","计划","工具派发","工具","private-kind"].map((kind,i)=>({
    sequence:i+1,kind,at:"private-time",detail:{reason:"private-message",result:"private-raw"},
  }));
  const goal={status:"running",events,outputs:{report:"private-path"}};
  root.render(h(GoalActivity,{goal}));
  assert.match(box.textContent,/模型已返回.*计划.*工具已派发.*工具已返回/);
  assert.doesNotMatch(box.textContent,/private|完成/);
  root.render(h(GoalActivity,{goal:{...goal,events:[{kind:"private"}]}}));
  assert.equal(box.textContent,"");
  root.render(h(GoalActivity,{goal:{events:[{sequence:1,kind:"无法继续",detail:"private"}]}}));
  assert.match(box.textContent,/无法继续/);
  assert.doesNotMatch(box.textContent,/private/);
});
