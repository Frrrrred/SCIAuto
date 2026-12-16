import test from "node:test";
import assert from "node:assert/strict";
import { dispatchWorkbenchPrompt, checkPendingHome, checkPendingTurn, releaseUnconfirmedTurn } from "./open_shell/api/turn-submit.js";
import { createWorkbenchLoader } from "./open_shell/api/workbench-loader.js";
import { createScopedRpcClient } from "./open_shell/api/rpc-client.js";
import { createDraftStore, draftKey } from "./open_shell/store/draft-store.js";
import { createWorkbenchStore } from "./open_shell/store/workbench-store.js";
import { subscribeSession } from "./open_shell/api/sse-sync.js";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ConversationWorkspace}] = await loadShell("workspaces/conversation-workspace.js");

function streamFixture(t, home = false) {
  const fixture = home ? editor("first prompt") : conversation();
  const {input, send} = fixture, {store, curPid: project, curCid: chat} = input;
  if (home) store.patch({activeProject:{id:project}});
  const {box, root} = mount(t);
  const key = draftKey(project,chat);
  function draw() {
    const {session,activeProject,outgoing} = store.getSnapshot();
    root.render(h(ConversationWorkspace,{session,activeProject,outgoing:outgoing?.[key],hideStarterDeck:true}));
  }
  const response = Promise.withResolvers(), calls = [];
  const frame = {project,id:"new",stopId:"one",active:"sent",preview:{prompt:fixture.draft(),
    text:"第一段",thinking:"private",step:2,maxSteps:3,focus:"核对数据"}};
  let deliver, intent, selected = true;
  t.after(store.subscribe(draw));
  const request = async (action,body) => {
    calls.push([action,body]);
    if (action==="home-status") return {project,id:frame.id,status:"sent",intent};
    if (action==="turn-preview") return structuredClone(frame);
    throw Error("unexpected request "+action);
  };
  const close = subscribeSession({project,chat,store,request,
    subscribe(_,fn) {deliver=fn;},loader:{matches:()=>selected}});
  t.after(close);
  const pending = send(async (action,body)=>{
    if(action.startsWith("ack-")) return {acknowledged:true};
    intent=body.intent;
    await response.promise;
    return {...receipt,intent};
  });
  return {...fixture,box,frame,calls,response,pending,close,
    switchAway(){selected=false;store.patch({session:{project,id:"other",messages:[]}});},
    deliver(id="new"){return deliver({project,chat:id,topic:"turn-preview"});}};
}

for(const home of [false,true]) test("renders prompt, public deltas and tool state before "+(home?"first":"existing")+" turn resolves",async t=>{
  const v=streamFixture(t,home);
  await tick();
  const prompt=v.draft();
  assert.ok(v.box.textContent.includes(prompt),v.box.textContent);
  await v.deliver(); await tick();
  assert.match(v.box.textContent,/第一段/);
  assert.match(v.box.textContent,/核对数据/);
  assert.doesNotMatch(v.box.textContent,/private/);
  v.frame.preview.text+="，第二段";
  await v.deliver(); await tick();
  assert.equal(v.box.textContent.split(prompt).length,2);
  assert.equal(v.box.textContent.split("第一段").length,2);
  assert.match(v.box.textContent,/第一段，第二段/);
  assert.deepEqual(v.calls.map(c=>c[0]),[...(home?["home-status"]:[]),"turn-preview","turn-preview"]);
  assert.equal(v.draft(),prompt);
  v.response.resolve(); await v.pending;
  v.input.store.patch({session:{project:"p",id:"new",active:null,messages:[
    {role:"user",turn:"one",content:prompt},{role:"assistant",turn:"one",content:"最终答案"}]}});
  await tick();
  assert.equal(v.box.textContent.split(prompt).length,2);
  assert.match(v.box.textContent,/最终答案/);
  assert.doesNotMatch(v.box.textContent,/第一段/);
  assert.equal(v.draft(),"");
});

test("the same live message accumulates public steps before the final, excluding private payloads",async t=>{
  const v=streamFixture(t);
  v.frame.preview.steps=[{step:1,status:"done",tool:"sciauto_list_files",input:"private-data"},
    {step:2,status:"running",tool:"sciauto_read_file",result:"private-result"}];
  await v.deliver(); await tick();
  assert.match(v.box.textContent,/浏览工程目录.*已完成/);
  assert.match(v.box.textContent,/读取工程文件.*执行中/);
  assert.doesNotMatch(v.box.textContent,/private/);
  v.frame.preview.steps[1].status="failed";
  await v.deliver(); await tick();
  assert.match(v.box.textContent,/读取工程文件.*失败/);
  v.response.resolve(); await v.pending;
});

test("stale preview reads and failed sends cannot leak into the next chat or erase drafts",async t=>{
  const v=streamFixture(t);
  await v.deliver("another");
  assert.equal(v.calls.length,0);
  const late=v.deliver();
  v.switchAway();
  await late; await tick();
  assert.doesNotMatch(v.box.textContent,/第一段|second question/);
  v.response.reject(Error("rejected")); await v.pending;
  assert.equal(v.draft(),"second question");
  assert.deepEqual(Object.keys(v.input.store.getSnapshot().outgoing),[]);
  assert.equal(v.calls.length,1);
});

test("reopened active jobs display server prompt and text without duplicating a published prompt",async t=>{
  const {box,root}=mount(t);
  const session={project:"p",id:"c",active:"sent",stopId:"j",messages:[],preview:{prompt:"样本",text:"观察中"}};
  for(const messages of [[],[{role:"user",turn:"j",content:"样本"}]]){
    root.render(h(ConversationWorkspace,{session:{...session,messages},activeProject:{id:"p"}}));
    await tick();
    assert.equal(box.textContent.split("样本").length,2);
    assert.match(box.textContent,/观察中/);
  }
});

test("readers get scoped preview text without controls, and a final tick fetches history", async t=>{
  const project="p",chat="chat";
  const store=createWorkbenchStore({activeProject:{id:project,role:"reader"},session:{project,id:chat}});
  let next,updates=0;
  const frame={project,id:chat,active:"sent",stopId:null,preview:{prompt:"Q",text:"A"}};
  const loader={matches:()=>true,loadSession(){updates++;store.patch({session:{project,id:chat,messages:[]}});}};
  const close=subscribeSession({project,chat,store,loader,subscribe(_,cb){next=cb;},request:async()=>({...frame})});
  t.after(close);
  await next({project,chat,topic:"turn-preview"});
  assert.equal(store.getSnapshot().session.preview?.text,"A");
  assert.equal(store.getSnapshot().session.stopId,null);
  frame.active=frame.preview=null;
  await next({project,chat,topic:"turn-preview"});
  assert.equal(updates,1);
  assert.equal(store.getSnapshot().session.preview,undefined);
});

for (const [reason,change] of [
  ["unknown",{active:"unknown",stopId:null,preview:null}],
  ["stopped",{active:"sent",stopId:null,preview:null}],
  ["new job",{active:"sent",stopId:"next",preview:{prompt:"other",text:"unconfirmed"}}],
  ["lost stop permission",{active:"sent",stopId:null,preview:{prompt:"Q",text:"unconfirmed"}}],
]) test("a preview alone retires obsolete controls and reloads once on "+reason,async t=>{
  t.mock.timers.enable({apis:["setTimeout"]});
  const project="p",chat="c",calls=[];
  const store=createWorkbenchStore({activeProject:{id:project},session:{
    project,id:chat,active:"sent",stopId:"prior",preview:{prompt:"Q",text:"prior reply"}}});
  let next;
  const loader={matches:()=>true,loadSession(pid,cid){calls.push(["conversation",pid,cid]);}};
  const close=subscribeSession({project,chat,store,loader,subscribe(_,cb){next=cb;},
    request:async action=>{calls.push([action]);return {project,id:chat,...change};}});
  t.after(close);
  await next({project,chat,topic:"turn-preview"});
  assert.equal(store.getSnapshot().session.preview,null);
  assert.equal(store.getSnapshot().session.stopId,null);
  t.mock.timers.tick(3600);
  assert.deepEqual(calls,[["turn-preview"],["conversation",project,chat]]);
});

for (const status of [401,403]) test("explicit preview denial removes visible live data and controls "+status,async t=>{
  const project="p",chat="c";
  const store=createWorkbenchStore({activeProject:{id:project},session:{
    project,id:chat,active:"sent",stopId:"j",preview:{prompt:"Q",text:"prior reply"},
    toolPermissions:{calls:[{job:"j",status:"pending"}]}}});
  let next;
  t.after(subscribeSession({project,chat,store,loader:{matches:()=>true},subscribe(_,cb){next=cb;},
    request:async ()=>{throw Object.assign(Error("denied"),{status});}}));
  await next({project,chat,topic:"turn-preview"});
  const {session}=store.getSnapshot();
  assert.ok(!session?.preview && !session?.stopId && !session?.toolPermissions);
});

test("home preview never follows a later job in the same reserved chat or erases the submitted draft",async t=>{
  const v=streamFixture(t,true);
  await v.deliver();
  v.frame.stopId="other";
  v.frame.preview.text="another turn";
  await v.deliver(); await tick();
  assert.doesNotMatch(v.box.textContent,/第一段|another turn/);
  assert.equal(v.draft(),"first prompt");
  await v.deliver();
  assert.equal(v.calls.length,3);
  v.response.reject(Error("rejected")); await v.pending;
  assert.equal(v.draft(),"first prompt");
});

const revision={past:"1".repeat(64),latest:"2".repeat(64),permissions:"3".repeat(64)};
test("a waiting tool requests its scoped approval panel while send-turn is unresolved",async t=>{
  const project="p",chat="c",calls=[];
  const store=createWorkbenchStore({activeProject:{id:project},session:{project,id:chat,stopId:"j",active:"sent"}});
  let next;
  const request=async(op,args)=>{
    calls.push(op);
    assert.deepEqual(args,op==="turn-preview"?{project,chat}:{project,chat,revision:null});
    if(op==="turn-preview")return {project,id:chat,active:"sent",stopId:"j",preview:{steps:[
      {step:1,tool:"sciauto_read_file",status:"waiting"}]}};
    if(op==="conversation-progress")return {project,id:chat,stopId:"j",revision,goals:[],toolPermissions:{calls:[{id:"req",status:"pending",job:"j"}]}};
  };
  t.after(subscribeSession({project,chat,store,request,loader:{matches:()=>true},
    subscribe(_,cb){next=()=>cb({topic:"turn-preview",project,chat});}}));
  await next(); await next();
  assert.equal(store.getSnapshot().session.toolPermissions?.calls?.[0]?.id,"req");
  assert.deepEqual(calls,["turn-preview","conversation-progress","turn-preview"]);
});

test("a live goal advances on a quiet event stream and stops refreshing on completion",async t=>{
  t.mock.timers.enable({apis:["setTimeout"]});
  const project="p",chat="c",calls=[];
  const goal={id:"g",status:"running",events:[]};
  const store=createWorkbenchStore({activeProject:{id:project},session:{project,id:chat,goals:[goal]}});
  const request=async(op,args)=>{
    calls.push(op);assert.deepEqual(args,{project,chat,revision:null});
    return {project,id:chat,revision,toolPermissions:{calls:[]},goals:[{...goal,status:"complete",events:[{sequence:1,kind:"完成"}]}]};
  };
  t.after(subscribeSession({project,chat,store,request,loader:{matches:()=>true},subscribe(){}}));
  const settle=()=>new Promise(resolve=>setImmediate(resolve));
  t.mock.timers.tick(2500);await settle();
  assert.equal(store.getSnapshot().session.goals[0].status,"complete");
  t.mock.timers.tick(2500);await settle();
  assert.deepEqual(calls,["conversation-progress"]);
});

test("goal events coalesce and quiet polls reuse the version without replacing history",async t=>{
  t.mock.timers.enable({apis:["setTimeout"]});
  const project="p",chat="c",calls=[],messages=[{role:"user",content:"long".repeat(20000)}];
  const goal={id:"g",status:"running",events:[]};
  const store=createWorkbenchStore({session:{project,id:chat,goals:[goal],messages}});
  let emit;
  const request=async(op,args)=>{
    calls.push([op,args.revision]);
    const frame={project,id:chat,revision,stopId:null};
    if(calls.length===1)return {...frame,goals:[goal],toolPermissions:{calls:[]}};
    if(calls.length===2)return frame;
    return {...frame,latestGoal:{...goal,status:"complete"},revision:{...revision,latest:"a".repeat(64)}};
  };
  t.after(subscribeSession({project,chat,store,request,loader:{matches:()=>true},
    subscribe(_,cb){emit=cb;}}));
  const fire=async ms=>{t.mock.timers.tick(ms);await new Promise(resolve=>setImmediate(resolve));};
  for(let i=0;i<30;i++)emit({project,chat,topic:"goal-progress"});
  await fire(150);
  const first=store.getSnapshot().session;
  assert.equal(calls.length,1);
  await fire(2000);
  assert.equal(store.getSnapshot().session,first);
  await fire(2000);
  const last=store.getSnapshot().session;
  assert.equal(last.goals[0].status,"complete");
  assert.equal(last.messages,messages);
  assert.deepEqual(calls,[null,revision,revision].map(rev=>["conversation-progress",rev]));
});

test("mismatched goal delta triggers a clean scoped read, stale responses cannot overwrite another selection",async t=>{
  t.mock.timers.enable({apis:["setTimeout"]});
  const project="p",chat="c",calls=[],late=Promise.withResolvers();
  const goal={id:"g",status:"running"};
  const store=createWorkbenchStore({session:{project,id:chat,goals:[goal]},permPreset:"ask"});
  let emit;
  const request=async(op,args)=>{
    calls.push([op,args.revision]);
    const frame={project,id:chat,revision,stopId:null};
    if(calls.length===2) return {...frame,latestGoal:{id:"other",status:"complete"}};
    if(calls.length===4) return late.promise;
    return {...frame,goals:[goal],toolPermissions:{calls:[],preset:"sandbox_auto"}};
  };
  t.after(subscribeSession({project,chat,store,request,loader:{matches:()=>true},
    subscribe(_,cb){emit=cb;}}));
  const wait=async ms=>{t.mock.timers.tick(ms);await new Promise(resolve=>setImmediate(resolve));};
  emit({topic:"goal-progress",project,chat:"other"});
  await wait(150);assert.deepEqual(calls,[]);
  await wait(2000);await wait(2000);
  assert.equal(store.getSnapshot().session.goals[0].id,"g");
  await wait(2000);await wait(2000);
  assert.deepEqual(calls,[null,revision,null,revision].map(rev=>["conversation-progress",rev]));
  const changed={project:"other",id:chat,goals:[]};
  store.patch({session:changed});
  late.resolve({project,id:chat,revision,goals:[goal],toolPermissions:{calls:[]}});
  await wait(50);
  assert.equal(store.getSnapshot().session,changed);
  assert.equal(store.getSnapshot().permPreset,"sandbox_auto");
});

test("without a single push event a pending turn still shows the first chunk and more before completion",async t=>{
  t.mock.timers.enable({apis:["setTimeout"]});
  const project="p",chat="c",calls=[];
  const store=createWorkbenchStore({activeProject:{id:project},session:{project,id:chat}});
  const request=async op=>{
    calls.push(op);
    return {project,id:chat,active:"sent",stopId:"j",preview:{prompt:"统计",text:calls.length===1?"均值":"均值为 5"}};
  };
  t.after(subscribeSession({project,chat,store,request,loader:{matches:()=>true},subscribe(){}}));
  store.patch({outgoing:{[draftKey(project,chat)]:{project,chat,intent:"i",prompt:"统计"}}});
  for (const [delay,expected] of [[800,"均值"],[500,"均值为 5"]]) {
    t.mock.timers.tick(delay);
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(store.getSnapshot().session.preview?.text,expected);
  }
  assert.deepEqual(calls,["turn-preview","turn-preview"]);
});

test("a stalled preview times out and the next tick recovers, navigation cancels only the pending read",async t=>{
  t.mock.timers.enable({apis:["setTimeout"]});
  const project="p",chat="c",calls=[];
  const store=createWorkbenchStore({activeProject:{id:project},session:{project,id:chat}});
  let next;
  const request=(op,_,signal)=>{
    calls.push({op,signal});
    if(calls.length===2)return {project,id:chat,active:"sent",stopId:"job",preview:{text:"recovered"}};
    return new Promise((_,reject)=>signal.addEventListener("abort",()=>reject(Error("cancelled"))));
  };
  const close=subscribeSession({project,chat,store,loader:{matches:()=>true},
    subscribe(_,cb){next=()=>cb({topic:"turn-preview",project,chat});},request});
  t.after(close);
  const blocked=next();
  t.mock.timers.tick(5500);
  assert.ok(calls[0].signal.aborted);
  await blocked;
  await next();
  assert.equal(store.getSnapshot().session.preview.text,"recovered");
  const navigating=next();
  close();
  await navigating;
  assert.ok(calls[2].signal.aborted);
  assert.deepEqual(calls.map(r=>r.op),Array(3).fill("turn-preview"));
});

test("a preview event is never permission to display another home reservation", async t=>{
  const project="p",chat="",store=createWorkbenchStore({activeProject:{id:project}});
  store.patch({outgoing:{[draftKey(project,chat)]:{project,chat,intent:"this",prompt:"Q"}}});
  let next;
  const calls=[];
  const close=subscribeSession({project,chat,store,loader:{matches:()=>true},subscribe(_,cb){next=cb;},
    request:async action=>{calls.push(action);return {project,id:"other",intent:"different"};}});
  t.after(close);
  await next({project,chat:"other",topic:"turn-preview"});
  assert.deepEqual(calls,["home-status"]);
  assert.equal(store.getSnapshot().session,null);
});

function editor(text = "question", chat = "") {
  const store = createWorkbenchStore(), draftStore = createDraftStore();
  const opened = [], calls = [];
  const input = {
    curPid: "p", curCid: chat, session: chat ? { id: chat, model: "m" } : null,
    catalog: { version: "v", recommended: "m", items: [{ id: "m" }] },
    store, draftStore, overrideText: null,
    stagedFiles: [{ ref: { stagedReceipt: "file" } }],
    setStagedFiles(update) { input.stagedFiles = update(input.stagedFiles); },
    followProject(...args) { opened.push(args); },
    loadSession(...args) { opened.push(args); },
  };
  draftStore.setDraft("p", chat, text);
  const draft = () => draftStore.getDraft("p", chat);
  const send = respond => dispatchWorkbenchPrompt({
    ...input, rawText: draft(),
    req(action, body) { calls.push([action, body]); return respond(action, body); },
  });
  return { input, draft, opened, calls, send };
}

const lost = () => { throw Error("reply lost"); };
const receipt = { project: "p", id: "new", status: "done" };

function conversation() {
  const fixture = editor("second question", "new");
  const {input} = fixture;
  input.session = {...input.session, project:"p", pendingTurn:null};
  input.activeProject = {id:"p",pendingHome:[]};
  input.store.patch({session:input.session, activeProject:input.activeProject});
  return fixture;
}

test("a verified unknown receipt opens the blocked turn without losing drafts or attachments",async()=>{
  for(const home of [true,false])for(const mode of ["current","other","invalid"]){
    const {input,send,draft,opened,calls}=home?editor():conversation();
    const original=draft();
    input.ownsSelection=()=>mode!=="other";
    await send((op,body)=>({...receipt,status:"unknown",intent:mode==="invalid"?"bad":body.intent}));
    assert.deepEqual(opened,mode==="current"?[["p","new"]]:[]);
    assert.equal(draft(),original);
    assert.equal(input.stagedFiles.length,1);
    assert.equal(calls.length,1);
    if(mode==="current")assert.equal(input.store.getSnapshot().errorBanner,"");
  }
});

test("release retires the matching intent alone even when the final SSE arrives first",async()=>{
  for (const home of [true,false]) {
    const {input} = conversation();
    const {store,draftStore}=input, current=home?"":"new",other=home?"new":"";
    const session={...input.session,active:"unknown",unconfirmedJob:"job"};
    store.patch({session,activeProject:{...input.activeProject,role:"owner"}});
    const original="a".repeat(32),next="b".repeat(32);
    const intent=chat=>draftStore.intentFor("p",chat,"same message",()=>next);
    for (const chat of [current,other]) draftStore.intentFor("p",chat,"same message",()=>original);
    let refreshed=false;
    await releaseUnconfirmedTurn({store,draftStore,session,ownsSelection:()=>true,refresh:()=>{refreshed=true;},
      req:async(op,body)=>{
        assert.equal(op,"release-unconfirmed-turn");
        store.patch({session:input.session});
        return {...body,released:true,[home?"homeIntent":"turnIntent"]:original};
      }});
    assert.equal(intent(current),next);
    assert.equal(intent(other),original);
    assert.ok(refreshed,"the project contains first-turn reminders not included in SSE");
  }
});

test("a new draft with the same text survives completion, unrelated edits do not retain a sent draft",async()=>{
  for(const same of [true,false]){
    const {input,send,draft}=conversation(),reply=Promise.withResolvers();
    const pending=send(async(op,body)=>{
      if(op==="ack-turn")return {acknowledged:true};
      await reply.promise;
      return {...receipt,intent:body.intent};
    });
    const chat=same?"new":"other";
    input.draftStore.setDraft("p",chat,"");
    input.draftStore.setDraft("p",chat,"second question");
    reply.resolve();await pending;
    assert.equal(draft(),same?"second question":"");
    assert.equal(input.stagedFiles.length,0);
  }
});

test("an explicit failure cannot consume a draft or attachment even alongside an old success status",async()=>{
  const {input,send,draft,calls,opened}=conversation();
  await send((op,body)=>({...receipt,intent:body.intent,ok:false,message:"会话请求已拒绝"}));
  assert.equal(draft(),"second question");
  assert.equal(input.stagedFiles.length,1);
  assert.deepEqual(calls.map(([op])=>op),["send-turn"]);
  assert.deepEqual(opened,[]);
  assert.match(input.store.getSnapshot().errorBanner,/已拒绝/);
});

test("a follow-up with a lost reply checks the original chat and never sends the prompt twice", async () => {
  for (const error of [null, new TypeError("offline"), new SyntaxError("truncated"), Object.assign(Error(),{status:502})]) {
    const {send, calls, opened, draft, input} = conversation();
    await send((op, body) => {
      if (op === "send-turn" && error) throw error;
      if (op === "ack-turn") return {acknowledged:true};
      return {...receipt,intent:body.intent};
    });
    const {intent,trackReceipt} = calls[0][1];
    assert.equal(trackReceipt,true);
    assert.deepEqual(calls.map(([op])=>op), error ? ["send-turn","turn-status","ack-turn"] : ["send-turn","ack-turn"]);
    for (const [,body] of calls.slice(1)) assert.deepEqual(body,{project:"p",chat:"new",intent});
    assert.equal(draft(),"");
    assert.equal(input.stagedFiles.length,0);
    assert.deepEqual(opened,[["p","new"]]);
  }
});

test("a tracked follow-up never accepts a missing or contradictory identity", async () => {
  for (const partial of [{status:"done"}, {id:"wrong"}, {intent:"wrong"}, {project:"other"}, {chat:"other"}]) {
    const {send, calls, draft, input} = conversation();
    await send((op,body) => partial.status ? partial : {...receipt,intent:body.intent,...partial});
    assert.deepEqual(calls.map(([op])=>op),["send-turn"]);
    assert.equal(draft(),"second question");
    assert.equal(input.stagedFiles.length,1);
    assert.ok(input.store.getSnapshot().errorBanner);
  }
});

test("an absent response or goal state cannot stand in for a follow-up",async()=>{
  for(const status of [null,"running","complete","paused","resume"]) {
    const {send,draft,input,calls}=conversation();
    await send((op,body)=>status ? {...receipt,intent:body.intent,status} : null);
    assert.match(input.store.getSnapshot().errorBanner,/无法核实/);
    assert.equal(draft(),"second question");
    assert.equal(calls.length,1);
  }
});

test("half-loaded or mismatched sessions cannot fall back to an untracked send",async()=>{
  for(const session of [null,{id:"elsewhere",project:"p"},{id:"new",project:"other"},{id:"",project:"p"},{id:"new",project:""}]){
    const {input,send,calls,draft}=conversation();
    input.session=session;
    await send(lost);
    assert.deepEqual(calls,[]);
    assert.match(input.store.getSnapshot().errorBanner,/会话/);
    assert.equal(draft(),"second question");
  }
});

test("a stale project cannot submit a decision or turn through an old chat",async()=>{
  for(const decisionPayload of [null,{kind:"proceed"}]){
    const {input,send,calls,draft}=conversation();
    input.activeProject={id:"another"};
    input.decisionPayload=decisionPayload;
    await send(lost);
    assert.deepEqual(calls,[]);
    assert.match(input.store.getSnapshot().errorBanner,/会话/);
    assert.equal(draft(),"second question");
  }
});

test("a late automatic acknowledgement never clears a newer receipt or subsequent edits",async()=>{
  const {input,send,calls,draft}=conversation();
  const {store,session,draftStore}=input;
  const next={id:"new",intent:"b".repeat(32)};
  await send((op,body)=>{
    if(op==="send-turn")return {...receipt,intent:body.intent};
    store.patch({session:{...session,pendingTurn:next}});
    draftStore.setDraft("p","new","next draft");
    return {acknowledged:true};
  });
  assert.deepEqual(calls.map(([op])=>op),["send-turn","ack-turn"]);
  assert.equal(store.getSnapshot().session.pendingTurn,next);
  assert.equal(draft(),"next draft");
});

test("an acknowledged intent is released even when navigation or a refresh removes the marker first",async()=>{
  for(const detached of [true,false]){
    const {input,send,calls}=conversation();
    const {store,draftStore,session}=input;
    await send(lost);
    const item={id:"new",intent:calls[0][1].intent};
    store.patch({session:{...session,pendingTurn:item}});
    await checkPendingTurn(store,async op=>{
      if(op==="turn-status")return {...receipt,intent:item.intent};
      store.patch({session:detached?null:session});
      return {acknowledged:true};
    },item,draftStore);
    assert.equal(store.getSnapshot().session,detached?null:session);
    store.patch({session});
    await send(lost);
    assert.equal(calls[1][0],"send-turn");
    assert.notEqual(calls[1][1].intent,item.intent);
  }
});

test("follow-up retries require proof of non-reservation and retain the original identifier", async () => {
  const {send, draft, calls} = conversation();
  await send(lost);
  for (const value of [null, [], {status:"done"}]) {
    await send(()=>value);
    assert.equal(calls.at(-1)[0],"turn-status");
    assert.equal(draft(),"second question");
  }
  await send((op,body)=>op==="turn-status" ? {} : op==="send-turn" ? {...receipt,intent:body.intent} : {acknowledged:true});
  assert.deepEqual(calls.slice(-3).map(([op])=>op),["turn-status","send-turn","ack-turn"]);
  assert.ok(calls.every(([,body])=>body.intent===calls[0][1].intent));
  assert.equal(draft(),"");
});

test("after reopening, checking a pending turn preserves the draft and releases only the confirmed intent", async () => {
  const {input,send,calls,draft} = conversation();
  const {store,draftStore} = input;
  await send(lost);
  const item={id:"new",intent:calls[0][1].intent};
  input.session = {...input.session,pendingTurn:item};
  store.patch({session:input.session});
  await send(lost);
  assert.equal(calls.length,1);
  assert.match(store.getSnapshot().errorBanner,/核对/);
  const reads=[];
  await checkPendingTurn(store,async (op,body)=>{
    reads.push([op,body]);
    return op==="turn-status" ? {...receipt,intent:item.intent} : {acknowledged:true};
  },item,draftStore);
  assert.deepEqual(reads.map(([op])=>op),["turn-status","ack-turn"]);
  for (const [,body] of reads) assert.deepEqual(body,{project:"p",chat:"new",intent:item.intent});
  assert.equal(store.getSnapshot().session.pendingTurn,null);
  assert.match(store.getSnapshot().noticeBanner.text,/消息已完成/);
  assert.equal(draft(),"second question");
  assert.equal(input.stagedFiles.length,1);
  input.session=store.getSnapshot().session;
  await send(lost);
  assert.equal(calls[1][0],"send-turn");
  assert.notEqual(calls[1][1].intent,item.intent);
});

test("late checks cannot restore stale status or accept a contradictory chat alias",async()=>{
  const {input:{store,draftStore,session}}=conversation();
  const item={id:"new",intent:"a".repeat(32)};
  store.patch({session:{...session,pendingTurn:item}});
  const response={...receipt,intent:item.intent};
  await checkPendingTurn(store,async op=>op==="turn-status"?{...response,chat:"other"}:{acknowledged:true},item,draftStore);
  assert.equal(store.getSnapshot().session.pendingTurn,item);
  const slow=Promise.withResolvers();
  const pending=checkPendingTurn(store,()=>slow.promise,item,draftStore);
  await checkPendingTurn(store,async op=>op==="turn-status"?response:{acknowledged:true},item,draftStore);
  slow.resolve({...response,status:"queued"});
  await pending;
  assert.match(store.getSnapshot().noticeBanner.text,/消息已完成/);
  assert.equal(store.getSnapshot().session.pendingTurn,null);
});

test("a session read started before confirmation cannot resurrect a cleared receipt",async()=>{
  const {input:{store,draftStore,session}}=conversation();
  const item={id:"new",intent:"b".repeat(32)};
  const stale=Promise.withResolvers();
  let reads=0;
  const loader=createWorkbenchLoader(createScopedRpcClient(async op=>{
    if(op==="open")return {id:"p",chats:[{id:"new"}]};
    if(op==="conversation") {
      reads++;
      if(reads===2)return stale.promise;
      return {...session,pendingTurn:reads===1?item:null};
    }
    if(op==="models")return {version:"v",items:[]};
    return {};
  }),store,draftStore);
  await loader.open("p","new");
  const previous=loader.loadSession("p","new");
  await checkPendingTurn(store,async op=>op==="turn-status"?{...receipt,intent:item.intent}:{acknowledged:true},
    item,draftStore,loader.loadSession);
  stale.resolve({...session,pendingTurn:item});
  await previous;
  assert.equal(store.getSnapshot().session.pendingTurn,null);
  assert.equal(store.getSnapshot().catalog.version,"v");
  loader.dispose();
});

test("pending input cannot turn into an automatic supplement or a new goal",async()=>{
  for(const text of ["second question","/goal follow"]) {
    const {input,send,calls,draft}=conversation();
    input.session={...input.session,active:"sent",stopId:"job",pendingTurn:{id:"new",intent:"a".repeat(32)}};
    input.stagedFiles=[];
    input.draftStore.setDraft("p","new",text);
    await send(lost);
    assert.deepEqual(calls,[]);
    assert.equal(draft(),text);
    assert.match(input.store.getSnapshot().errorBanner,/核对/);
  }
});

test("uncertain, stale or mismatched follow-up receipts cannot remove a newer notification",async()=>{
  for (const mode of ["queued","sent","armed","unknown","running","wrong","switched","bad-ack","newer","failed","stopped"]) {
    const {input}=conversation();
    const {store,draftStore}=input, item={id:"new",intent:"a".repeat(32)};
    const session={...input.session,pendingTurn:item};
    store.patch({session});
    const actions=[];
    await checkPendingTurn(store,async op=>{
      actions.push(op);
      if(op==="ack-turn"){
        if(mode==="newer") store.patch({session:{...session,pendingTurn:{...item,intent:"b".repeat(32)}},errorBanner:"keep"});
        return {acknowledged:mode!=="bad-ack"};
      }
      if(mode==="switched") store.patch({session:{...session,id:"other"},errorBanner:"keep"});
      return {...receipt,intent:mode==="wrong"?"bad":item.intent,
        status:["wrong","switched","bad-ack","newer"].includes(mode)?"done":mode};
    },item,draftStore);
    const acknowledged=["failed","stopped"].includes(mode);
    assert.deepEqual(actions,acknowledged||["newer","bad-ack"].includes(mode)?["turn-status","ack-turn"]:["turn-status"]);
    const state=store.getSnapshot();
    assert.equal(state.session.pendingTurn?.intent,acknowledged?undefined:mode==="newer"?"b".repeat(32):item.intent);
    if(["switched","newer"].includes(mode)) assert.equal(state.errorBanner,"keep");
    if(["wrong","bad-ack","running"].includes(mode)) assert.ok(state.errorBanner);
  }
});

test("tracked home submission acknowledges the original receipt, never retries a successful write on ack loss", async () => {
  for (const fail of [true,false]) {
    const {send, calls, draft, opened} = editor();
    await send((op, body) => {
      if (op === "start-home-turn") return {...receipt, intent:body.intent};
      if (fail) throw Error("lost ack");
      return {acknowledged:true};
    });
    assert.equal(calls[0][1].trackReceipt, true);
    assert.deepEqual(calls[1], ["ack-home-turn", {project:"p", chat:"new", intent:calls[0][1].intent}]);
    assert.equal(draft(), "");
    assert.deepEqual(opened, [["p","new"]]);
  }
});

test("a new workbench can confirm its open chat without replaying the original turn or claiming another draft", async () => {
  const intent = "a".repeat(32), item = {id:"new", intent};
  for (const status of ["done","running","complete","failed","stopped","queued","unknown","sent","blocked","ready","resume"]) {
    const project = {id:"p", chats:[{id:"new"}], pendingHome:[item,{id:"other",intent:"b".repeat(32)}]};
    const store = createWorkbenchStore({activeProject:project,session:{id:"new",project:"p"}});
    const calls = [];
    await checkPendingHome(store, async (op, body) => {
      calls.push([op,body]);
      if (op === "home-status") return {...receipt,intent,status};
      return {acknowledged:true};
    }, item);
    assert.deepEqual(calls[0], ["home-status",{project:"p",intent,chat:"new"}]);
    const verified = ["done","running","complete","failed","stopped","ready","resume","blocked"].includes(status);
    assert.deepEqual(calls.slice(1), verified ? [["ack-home-turn",{project:"p",chat:"new",intent}]] : []);
    assert.deepEqual(store.getSnapshot().activeProject.pendingHome, verified ? project.pendingHome.slice(1) : project.pendingHome);
    assert.match(store.getSnapshot().noticeBanner.text, /首发/);
  }
});

test("reopening the original chat cannot silently turn a first-turn retry into a follow-up", async () => {
  for (const text of ["question", "/goal study"]) {
    const { input, draft, calls, send } = editor(text, "new");
    input.activeProject = {id:"p", pendingHome:[{id:"new",intent:"a".repeat(32)}]};
    await send(() => receipt);
    assert.deepEqual(calls, []);
    assert.match(input.store.getSnapshot().errorBanner,/核对/);
    assert.equal(draft(),text);
    assert.equal(input.stagedFiles.length,1);
  }
});

test("older projects without tracked home receipts can continue an existing chat", async () => {
  const {input,calls,send,draft} = editor("continue", "new");
  input.activeProject = {id:"p",chats:[{id:"new"}]};
  await send(() => receipt);
  assert.deepEqual(calls.map(([op]) => op), ["send-turn"]);
  assert.equal(draft(), "");
});

test("a late, malformed or mismatched receipt never acknowledges or hides someone else's task", async () => {
  const intent = "a".repeat(32), item = {id:"new",intent};
  for (const result of [null,{},receipt,{...receipt,intent:"wrong"},{...receipt,intent,project:"other"},
      {...receipt,intent,id:"wrong"}, {...receipt,intent,status:"bogus"}, "switched","offline","bad-ack"]) {
    const project = {id:"p",chats:[{id:"new"}],pendingHome:[item]};
    const store = createWorkbenchStore({activeProject:project,session:{id:"new",project:"p"}});
    const calls = [];
    await checkPendingHome(store, async op => {
      calls.push(op);
      if (op === "ack-home-turn") return {};
      if (result === "offline") throw Error("offline");
      if (result === "switched") store.patch({activeProject:{id:"other"},errorBanner:"keep"});
      return typeof result === "string" ? {...receipt,intent} : result;
    }, item);
    assert.deepEqual(calls, result === "bad-ack" ? ["home-status","ack-home-turn"] : ["home-status"]);
    if (result === "switched") assert.equal(store.getSnapshot().errorBanner,"keep");
    else {
      assert.equal(store.getSnapshot().activeProject.pendingHome.length,1);
      assert.ok(store.getSnapshot().errorBanner);
      if (result === null) assert.match(store.getSnapshot().errorBanner, /无法核实原任务/);
    }
  }
});

test("fetch and JSON failures after a first write recover once without waiting for another click", async () => {
  for (const error of [new TypeError("fetch failed"), new SyntaxError("truncated JSON"), Object.assign(Error("gateway"), { status: 502 })]) {
    const { calls, draft, opened, send } = editor();
    await send(action => {
      if (action === "start-home-turn") throw error;
      return receipt;
    });
    assert.deepEqual(calls.map(([action]) => action), ["start-home-turn", "home-status"]);
    assert.deepEqual(calls[1][1], { project: "p", intent: calls[0][1].intent });
    assert.equal(draft(), "");
    assert.deepEqual(opened, [["p", "new"]]);
  }
});

test("automatic recovery neither replays an absent reservation nor masks a rejection", async () => {
  for (const status of [403, 503]) {
    const { calls, draft, input, opened, send } = editor();
    await send(action => {
      if (action === "start-home-turn") throw Object.assign(Error("original error"), { status });
      return {};
    });
    assert.deepEqual(calls.map(([action]) => action), status === 403 ? ["start-home-turn"] : ["start-home-turn", "home-status"]);
    assert.equal(input.store.getSnapshot().errorBanner, "original error");
    assert.equal(draft(), "question");
    assert.equal(input.stagedFiles.length, 1);
    assert.deepEqual(opened, []);
  }
});

test("a retry reads the first receipt by project and original intent without dispatching again", async () => {
  for (const [text, status] of [["hi", "done"], ["/goal study", "running"], ["/GOAL\nstudy", "complete"]]) {
    const { input, draft, opened, calls, send } = editor(text);
    await send(lost);
    input.catalog.version = "refreshed";
    await send(() => ({ ...receipt, status }));
    assert.deepEqual(calls.map(([action]) => action), ["start-home-turn", "home-status"]);
    assert.deepEqual(calls[1][1], { project: "p", intent: calls[0][1].intent });
    assert.equal(draft(), "");
    assert.deepEqual(input.stagedFiles, []);
    assert.deepEqual(opened, [["p", "new"]]);
  }
});

test("only an explicit empty lookup allows retrying an unreserved first turn with its original intent", async () => {
  const { input, draft, opened, calls, send } = editor();
  await send(lost);
  for (const result of [null, [], { id: "missing" }, { ...receipt, project: "other" }, { ...receipt, status: "queued" }]) {
    await send(() => result);
    assert.equal(draft(), "question");
    assert.equal(input.stagedFiles.length, 1);
    assert.ok(input.store.getSnapshot().errorBanner);
  }
  await send(lost);
  assert.equal(calls.slice(1).every(([action]) => action === "home-status"), true);
  await send(action => action === "home-status" ? {} : receipt);
  assert.deepEqual(calls.slice(-2).map(([action]) => action), ["home-status", "start-home-turn"]);
  assert.equal(new Set(calls.map(([, body]) => body.intent)).size, 1);
  assert.deepEqual(opened, [["p", "new"]]);
});

test("a selection change while checking a receipt cannot trigger a new write or take later home edits", async () => {
  for (const result of [{}, receipt]) {
    const { input, draft, opened, calls, send } = editor();
    let current = true;
    input.ownsSelection = () => current;
    await send(lost);
    await send(() => {
      current = false;
      input.draftStore.setDraft("p", "", "another question");
      input.stagedFiles = [...input.stagedFiles, { ref: { stagedReceipt: "added" } }];
      input.store.patch({ errorBanner: "other project" });
      return result;
    });
    assert.deepEqual(calls.map(([action]) => action), ["start-home-turn", "home-status"]);
    assert.equal(draft(), "another question");
    assert.equal(input.draftStore.getDraft("p", "new"), "");
    assert.equal(input.stagedFiles.length, result.id ? 1 : 2);
    assert.equal(input.stagedFiles.at(-1).ref.stagedReceipt, "added");
    assert.deepEqual(opened, []);
    assert.equal(input.store.getSnapshot().errorBanner, "other project");
    assert.deepEqual(input.store.getSnapshot().sendingKeys, []);
  }
});

test("new conversations and goals require a nonblank string ID before clearing local inputs", async () => {
  for (const [text, chat, status] of [["ask", "", "done"], ["/goal study", "chat", "accepted"], ["/clear", "chat", "done"]]) {
    for (const id of [undefined, "  ", {}, 2]) {
      const { input, draft, opened, send } = editor(text, chat);
      await send(() => ({ project: "p", status, id }));
      assert.equal(draft(), text);
      assert.equal(input.stagedFiles.length, 1);
      assert.deepEqual(opened, []);
      assert.ok(input.store.getSnapshot().errorBanner);
    }
  }
});

test("late chat receipts never navigate back or clear the next draft and attachments", async () => {
  for (const text of ["ask", "/goal study"]) {
    const { input, draft, opened, send } = editor(text, "chat");
    let current = true;
    input.ownsSelection = () => current;
    await send(action => {
      current = false;
      input.draftStore.setDraft("p", "chat", "follow-up");
      input.stagedFiles = [...input.stagedFiles, { ref: { stagedReceipt: "second" } }];
      return action === "start-goal" ? { id: "goal", status: "accepted" } : { status: "done" };
    });
    assert.equal(draft(), "follow-up");
    assert.deepEqual(input.stagedFiles, [{ ref: { stagedReceipt: "second" } }]);
    assert.deepEqual(opened, []);
  }
});

test("a contradictory receipt cannot consume the pending intent, draft, or files", async () => {
  for (const [text, chat, result] of [["ask", "", receipt], ["ask", "c", { status: "done" }],
      ["/goal study", "c", { id: "goal", status: "accepted" }]]) {
    for (const mismatch of [{ intent: "another" }, { project: "elsewhere" }, { chat: "other" }]) {
      const { input, draft, opened, calls, send } = editor(text, chat);
      await send(() => ({ ...result, ...mismatch }));
      assert.equal(draft(), text);
      assert.equal(input.stagedFiles.length, 1);
      assert.deepEqual(opened, []);
      assert.ok(input.store.getSnapshot().errorBanner);
      await send(() => result);
      assert.equal(calls[0][1].intent, calls[1][1].intent);
      assert.equal(draft(), "");
    }
  }
});

test("stale handoff and permission commands cannot clear a replacement draft", async () => {
  for (const rawText of ["/handoff", "/permissions ask"]) {
    const { input, draft } = editor("replacement", "c");
    input.session.toolPermissions = { preset: "sandbox_auto", policyVersion: "v1" };
    await dispatchWorkbenchPrompt({ ...input, rawText, req: async () => ({ preset: "ask", policyVersion: "v2" }) });
    assert.equal(draft(), "replacement");
  }
});

test("supplement receipts must include this active job's exact intent and content", async () => {
  const { input, draft, opened, calls, send } = editor("more", "c");
  input.session = { active: "sent", stopId: "job" };
  input.stagedFiles = [];
  const list = (body, change) => ({ supplements: [{ job: body.job, intent: body.intent, text: body.text, state: "waiting", ...change }] });
  for (const change of [null, { job: "old" }, { intent: "other" }, { text: "wrong" }, { state: "withdrawn" }, { state: "unused" }]) {
    await send((_, body) => change ? list(body, change) : { supplements: [] });
    assert.equal(draft(), "more");
    assert.deepEqual(opened, []);
  }
  await send((_, body) => list(body, { state: "bound" }));
  assert.equal(new Set(calls.map(([, body]) => body.intent)).size, 1);
  assert.equal(draft(), "");
  assert.deepEqual(opened, [["p", "c"]]);
});
