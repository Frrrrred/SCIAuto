import assert from "node:assert/strict";
import test from "node:test";
import { createWorkbenchLoader, projectActions } from "./open_shell/api/workbench-loader.js";
import { createScopedRpcClient } from "./open_shell/api/rpc-client.js";
import { createWorkbenchStore } from "./open_shell/store/workbench-store.js";
import { createDraftStore } from "./open_shell/store/draft-store.js";
import { createCoalescedSseSync, subscribeSession } from "./open_shell/api/sse-sync.js";
import { createConversation, dispatchWorkbenchPrompt } from "./open_shell/api/turn-submit.js";

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

test("a clone missing from the returned list cannot redirect or report success for a different project",async()=>{
  const store=createWorkbenchStore(),opened=[];
  const actions=projectActions({store,curPid:"a",curCid:"one",ownsSelection:()=>true,
    request:async op=>op==="clone-project"?{id:"copy"}:[{id:"a"}],
    loader:{open:id=>opened.push(id)},navigateProject:id=>opened.push(id)});
  await assert.rejects(actions.onCloneProject("copy"),/工程清单/);
  assert.deepEqual(opened,[]);
  assert.ok(!store.getSnapshot().noticeBanner);
});

test("post-rewind refresh preserves the selected session on failure and retries only reads", async () => {
  const store = createWorkbenchStore(), drafts = createDraftStore();
  let fail, generation = 0;
  const loader = createWorkbenchLoader(createScopedRpcClient(async op => {
    if (op === fail) throw Error("read failed");
    if (op === "open") return {id:"p",chats:[{id:"c"}],generation};
    if (op === "conversation") return {id:"c",project:"p",generation};
    if (op === "models") return {version:"v",items:[]};
    return {};
  }),store,drafts);
  await loader.open("p","c");
  generation++;
  for (fail of ["open","conversation"]) {
    await assert.rejects(loader.refreshAfterRewind("p","c"), /read failed/);
    assert.equal(store.getSnapshot().activeProject.id,"p");
    assert.equal(store.getSnapshot().session.id,"c");
    assert.equal(store.getSnapshot().catalog.retry,"session");
  }
  fail = "";
  await loader.refreshAfterRewind("p","c");
  assert.equal(store.getSnapshot().session.generation,1);
  assert.equal(store.getSnapshot().activeProject.generation,1);
  assert.equal(store.getSnapshot().catalog.version,"v");
});

test("new chat navigation requires the requested project and an unambiguous successful id", async () => {
  const store=createWorkbenchStore(),visits=[];
  for(const reply of [{id:"next"},{id:"next",project:"other"},{id:"next",project:"p",ok:false},{project:"p",id:"  "}]){
    await createConversation(store,async()=>reply,"p",(...target)=>visits.push(target),()=>true);
    assert.deepEqual(visits,[]);
    assert.match(store.getSnapshot().errorBanner,/新会话|新建对话/);
  }
  await createConversation(store,async()=>({project:"p",id:"next"}),"p",(...target)=>visits.push(target),()=>true);
  assert.deepEqual(visits,[["p","next"]]);
});

test("invalid handoff echoes cannot consume an intent or redirect a window", async () => {
  const reply={ok:true,sourceChat:"c",project:"p",targetChatId:"next",id:"next"};
  let echo;
  const intents=new Set();
  const client=createScopedRpcClient(async(_,payload)=>{
    intents.add(payload.args.intent);
    return {...reply,...echo};
  });
  for(echo of [{project:undefined},{sourceChat:undefined},{id:"other"},{sourceChat:"wrong"},{id:" ",targetChatId:" "}]){
    await assert.rejects(client.handoff("p","c"),/交接/);
  }
  echo={};
  assert.equal(await client.handoff("p","c"),"next");
  assert.equal(intents.size,1);
});

test("both handoff buttons share a flight and retry unconfirmed work with the same id", async () => {
  const calls = [];
  const client = createScopedRpcClient(async (action, payload) => {
    calls.push(payload);
    if (calls.length === 1) throw Error("lost reply");
    if (calls.length === 2) return {ok:true,sourceChat:"other",id:"stale"};
    return {ok:true,sourceChat:payload.args.chat,project:payload.project,targetChatId:"next"};
  });
  const first = client.handoff("project","chat"," note ");
  assert.equal(client.handoff("project","chat","note"), first);
  await assert.rejects(first,/lost reply/);
  await assert.rejects(client.handoff("project","chat","note"));
  assert.equal(await client.handoff("project","chat","note"),"next");
  assert.equal(calls.length,3);
  assert.equal(calls[0].args.customNote,"note");
  assert.match(calls[0].args.intent,/^[a-f0-9]{32}$/);
  assert.equal(new Set(calls.map(c=>c.args.intent)).size,1);
  await client.handoff("project","chat","note");
  assert.notEqual(calls[0].args.intent,calls[3].args.intent);
});

test("a mismatched project cannot receive the landing draft or start dependent reads", async () => {
  const store = createWorkbenchStore(), drafts = createDraftStore(), calls = [];
  drafts.setDraft("", "", "pending");
  const loader = createWorkbenchLoader(createScopedRpcClient(async op => {
    calls.push(op);
    return {id:"other",chats:[{id:"c"}]};
  }), store, drafts);
  await loader.open("requested");
  assert.deepEqual(calls, ["open"]);
  assert.equal(drafts.getDraft("", ""), "pending");
  assert.equal(store.getSnapshot().activeProject, null);
  assert.equal(store.getSnapshot().catalog.retry, "project");
});

test("claiming a landing draft is atomic and cleared drafts leave no empty entries behind", async () => {
  const drafts = createDraftStore(), store = createWorkbenchStore();
  drafts.setDraft("", "", "initial");
  const versions = [];
  drafts.subscribe(() => versions.push(drafts.getSnapshot()));
  const loader = createWorkbenchLoader(createScopedRpcClient(async op =>
    op === "open" ? {id:"p",chats:[]} : {version:"v",items:[]}),store,drafts);
  await loader.open("p");
  assert.deepEqual(versions.map(Object.values), [["initial"]]);
  drafts.clearDraft("p","");
  assert.deepEqual(drafts.getSnapshot(), {});
  assert.deepEqual(Object.values(versions[0]), ["initial"]);
  for (let i = 0; i < 200; i++) {
    drafts.setDraft("p",String(i),"one");
    drafts.setDraft("p",String(i),"");
  }
  assert.deepEqual(drafts.getSnapshot(), {});
});

test("a failed first project cannot pass its startup draft to another project", async () => {
  const store = createWorkbenchStore(), drafts = createDraftStore();
  drafts.setDraft("", "", "private draft A");
  let denied = true;
  const loader = createWorkbenchLoader(createScopedRpcClient(async (op, {project,chat}) => {
    if (op === "open") {
      if (project === "a" && denied) throw Error("unavailable");
      return {id:project, chats:[{id:"shared-chat-id"}]};
    }
    if (op === "conversation") return {project,id:chat};
    return {version:"v",items:[]};
  }),store,drafts);
  await loader.open("a");
  assert.equal(store.getSnapshot().catalog.retry, "project");
  await loader.open("b");
  assert.equal(drafts.getDraft("b","shared-chat-id"), "");
  denied = false;
  await loader.open("a");
  assert.equal(drafts.getDraft("a","shared-chat-id"), "private draft A");
  assert.equal(drafts.getDraft("",""), "");
});

test("opening a newly created chat while its first send is pending never copies that message back into the editor", async () => {
  for (const leave of [false, true]) {
    const store = createWorkbenchStore(), drafts = createDraftStore(), gate = deferred();
    let chats = [];
    const loader = createWorkbenchLoader(createScopedRpcClient(async (op, {project,chat}) => {
      if (op === "open") return {id:project, chats};
      if (op === "conversation") return {project,id:chat};
      return {version:"v",recommended:"m",items:[{id:"m"}]};
    }),store,drafts);
    await loader.open("a");
    drafts.setDraft("a","","sent once");
    const send = dispatchWorkbenchPrompt({rawText:"sent once", overrideText:null, curPid:"a", curCid:"",
      catalog:store.getSnapshot().catalog, store, draftStore:drafts, req:() => gate.promise, stagedFiles:[],
      setStagedFiles(){}, followProject(){}});
    if (leave) await loader.open("b");
    chats = [{id:"new"}];
    await loader.open("a");
    gate.resolve({id:"new", project:"a", status:"done"});
    await send;
    assert.equal(drafts.getDraft("a",""), "");
    assert.equal(drafts.getDraft("a","new"), "");
    assert.equal(store.getSnapshot().session.id, "new");
  }
});

test("typing while conversation details load keeps the draft with the selected chat", async () => {
  const store = createWorkbenchStore(), drafts = createDraftStore(), gate = deferred();
  const loader = createWorkbenchLoader(createScopedRpcClient(async (op, {chat}) => {
    if (op === "open") return {id:"p", chats:[{id:"a"},{id:"b"}]};
    if (op === "conversation") {
      await gate.promise;
      return {id:chat, project:"p"};
    }
    return {version:"v", items:[]};
  }), store, drafts);
  drafts.setDraft("", "", "start");
  // A landing draft may follow the default selection only if no chat was requested.
  const ready = loader.open("p");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(store.getSnapshot().session, null);
  assert.equal(loader.draftChatId, "a");
  drafts.setDraft("p", loader.draftChatId, text => text + " typing");
  gate.resolve();
  await ready;
  assert.equal(drafts.getDraft("p", loader.draftChatId), "start typing");
  const other = loader.open("p", "b", true);
  assert.equal(loader.draftChatId, "b");
  assert.equal(drafts.getDraft("p", loader.draftChatId), "");
  await other;
  assert.equal(drafts.getDraft("p", "a"), "start typing");
  assert.equal(drafts.getDraft("p", ""), "");
});

test("verified sessions start independent reads together and isolate panel failures", async () => {
  const store = createWorkbenchStore(), gate = deferred(), calls = [];
  const loader = createWorkbenchLoader(createScopedRpcClient(async (op, {args}) => {
    if (op === "open") return {id:"p",chats:[{id:"c"}]};
    if (op === "conversation") return {id:"c", project:"p", toolPermissions:{preset:"custom"}};
    calls.push(args?.action || op);
    await gate.promise;
    if (op === "models") return {items:[],version:"v"};
    if (args.action === "snapshot") throw Error("snapshot unavailable");
    if (args.action === "blind-vault") return {lockedPaths:["a"]};
    return {ok:true,totalCount:1,items:["pending"]};
  }),store,createDraftStore());
  const ready = loader.open("p","c");
  await new Promise(resolve => setImmediate(resolve));
  const started = [...calls];
  gate.resolve();
  await ready;
  assert.deepEqual(started.sort(), ["attention-queue","blind-vault","models","snapshot"]);
  assert.equal(store.getSnapshot().railSnap,null);
  assert.equal(store.getSnapshot().permPreset,"custom");
  assert.deepEqual(store.getSnapshot().sealedPaths,["a"]);
  assert.equal(store.getSnapshot().attentionQueue.totalCount,1);
});

test("a manual model refresh replaces a healthy but outdated catalog without reopening", async () => {
  const store = createWorkbenchStore(), calls = [];
  let version = "old";
  const loader = createWorkbenchLoader(createScopedRpcClient(async op => {
    calls.push(op);
    if (op === "open") return {id:"p",chats:[]};
    return {version, items:[{id:version}]};
  }),store,createDraftStore());
  await loader.open("p");
  version = "new";
  calls.length = 0;
  await loader.retryCatalog();
  assert.deepEqual(calls,["draft-models"]);
  assert.equal(store.getSnapshot().catalog.version,"new");
});

test("overview requests the global inbox count and accepts an older full snapshot", async () => {
  const store = createWorkbenchStore(), calls = [];
  const loader = createWorkbenchLoader(createScopedRpcClient(async (op,request) => {
    if (op === "open") return {id:"a",chats:[]};
    if (op === "mission-control") {
      calls.push(request);
      return {ok:true, summary:{inboxCount:4}, inbox:[], missions:[]};
    }
    return {version:"v",items:[]};
  }), store, createDraftStore());
  await loader.open("a");
  await loader.loadOverview("a");
  assert.deepEqual(calls,[{project:"a",op:"snapshot",args:{inboxCountOnly:true}}]);
  assert.equal(store.getSnapshot().inboxCount,4);
});

test("switching a known chat keeps the project overview in flight but cancels chat reads", async () => {
  const store = createWorkbenchStore(), gate = deferred(), reads = [];
  const client = createScopedRpcClient(async (op, args, signal) => {
    if (op === "open") return {id:"p",chats:[{id:"one"},{id:"two"}]};
    if (op === "conversation") return {id:args.chat, project:"p"};
    if (["process-monitor","mission-control","mentions"].includes(op)) {
      reads.push({op,signal});
      await gate.promise;
      return {ok:true,totalActive:3,safeMode:true,summary:{inboxCount:5}};
    }
    return {version:"v",items:[]};
  });
  const loader = createWorkbenchLoader(client,store,createDraftStore());
  await loader.open("p","one");
  const overview = loader.loadOverview("p");
  const mentions = client.scopedRequest("mentions","mentions");
  await loader.open("p","two",true);
  gate.resolve();
  await overview;
  assert.equal((await mentions).stale,true);
  assert.deepEqual(reads.map(r => [r.op,r.signal.aborted]), [
    ["process-monitor",false],["mission-control",false],["mentions",true],
  ]);
  assert.deepEqual(store.getSnapshot().procSummary,{totalActive:3,safeMode:true});
  assert.equal(store.getSnapshot().inboxCount,5);
  assert.equal(store.getSnapshot().session.id,"two");
});

test("a project switch ignores obsolete process and inbox updates without probing dependencies", async () => {
  const store = createWorkbenchStore(), gate = deferred(), diagnostics = [];
  const loader = createWorkbenchLoader(createScopedRpcClient(async (op,{project}) => {
    if (op === "open") return {id:project,chats:[]};
    if (op === "doctor") diagnostics.push(project);
    if (op === "process-monitor" && project === "a") await gate.promise;
    const n = project === "b" ? 2 : 1;
    return {ok:true,version:"v",items:[],totalActive:n,summary:{inboxCount:n},safeMode:op==="process-monitor" && project==="b"};
  }),store,createDraftStore());
  await loader.open("a");
  store.patch({sideChatContextFile:"a.csv",sideChatOpen:true,sideChatSeed:"private",manuscriptVerified:true});
  const old = loader.loadOverview("a");
  await loader.open("b");
  assert.equal(store.getSnapshot().sideChatContextFile, "");
  assert.equal(store.getSnapshot().sideChatOpen, false);
  assert.equal(store.getSnapshot().sideChatSeed, "");
  assert.equal(store.getSnapshot().manuscriptVerified,false);
  await loader.loadOverview("b");
  gate.resolve();
  await old;
  assert.deepEqual(diagnostics,[]);
  assert.deepEqual(store.getSnapshot().procSummary,{totalActive:2,safeMode:true});
  assert.equal(store.getSnapshot().inboxCount,2);
});

test("same-project overview preserves missing fields and accepts zero and false on refresh", async () => {
  const store = createWorkbenchStore(), gate = deferred();
  let monitor = {totalActive:1, safeMode:true}, mission = {ok:true, summary:{inboxCount:3}};
  const loader = createWorkbenchLoader(createScopedRpcClient(async (op,{project}) => {
    if (op === "open") return {id:project,chats:[]};
    if (op === "process-monitor") return monitor;
    if (op === "mission-control") {
      if (!mission) throw Error("offline");
      return mission;
    }
    return {ok:true,version:"v",items:[]};
  }), store, createDraftStore());
  await loader.open("a");
  await loader.loadOverview("a");
  assert.deepEqual(store.getSnapshot().procSummary,{totalActive:1,safeMode:true});
  monitor = {totalActive:3};
  mission = null;
  await loader.loadOverview("a");
  assert.equal(store.getSnapshot().inboxCount,3);
  assert.deepEqual(store.getSnapshot().procSummary,{totalActive:3,safeMode:true});
  monitor = gate.promise;
  const stale = loader.loadOverview("a");
  monitor = {totalActive:0,safeMode:false};
  mission = {ok:true,summary:{inboxCount:0},coverage:{complete:true,unavailableProjects:0,unavailableSources:[]}};
  await loader.loadOverview("a");
  gate.resolve({totalActive:4,safeMode:true});
  await stale;
  assert.equal(store.getSnapshot().inboxCount,0);
  assert.equal(store.getSnapshot().inboxCoverage.complete,true);
  mission = {ok:true};
  await loader.loadOverview("a");
  assert.equal(store.getSnapshot().inboxCount,null);
  assert.equal(store.getSnapshot().inboxCoverage,null);
  assert.deepEqual(store.getSnapshot().procSummary,{totalActive:0,safeMode:false});
});

test("manual handoffs never redirect other windows, automatic handoffs match the job and leave drafts alone",async t=>{
  const visits=[],reads=[];
  const project="a",chat="same";
  const session={project,id:chat,stopId:"current",messages:[{turn:"prior"}]};
  const event={topic:"handoff",project,chat};
  const auto={sourceChat:chat,job:"current",targetChat:"next",nextChatId:"next"};
  let editing=false,deliver;
  const close=subscribeSession({project,chat,loader:{matches:()=>true,loadOverview(){},loadSession(){reads.push("read");}},
    subscribe:(_,fn)=>{deliver=fn;},followSource:()=>editing?null:session,
    navigateProject:(...args)=>visits.push(args)});
  t.after(close);
  await deliver({...event,payload:{...auto,job:""}});
  assert.deepEqual(visits,[]);
  for(const override of [{project:"b"},{project:""},{chat:""},{payload:{...auto,sourceChat:"other"}},
    {payload:{...auto,job:"prior"}},{payload:{...auto,nextChatId:"different"}}]){
    await deliver({...event,payload:auto,...override});
  }
  editing=true;
  await deliver({...event,payload:auto});
  assert.deepEqual(visits,[]);
  assert.ok(reads.length);
  editing=false;
  await deliver({...event,payload:auto});
  session.stopId=null;
  session.messages.push({turn:"finished"});
  await deliver({...event,payload:{...auto,job:"finished",targetChat:"last",nextChatId:"last"}});
  assert.deepEqual(visits,[[project,"next"],[project,"last"]]);
});

test("a handoff survives overflow while an earlier event refresh is in progress", async ()=>{
  const first=deferred(), delivered=[];
  const sync=createCoalescedSseSync(async ({events})=>{
    delivered.push(events);
    await first.promise;
  },{windowMs:60000});
  sync.push({topic:"turn"});
  const pending=sync.flushNow();
  const handoff={topic:"session-handoff",payload:{targetChat:"next"}};
  sync.push(handoff);
  for(let i=0;i<600;i++)sync.push({topic:"turn",seq:i});
  first.resolve();
  await pending;
  await sync.flushNow();
  sync.dispose();
  assert.ok(delivered[1].some(ev=>ev.topic==="resync"));
  assert.deepEqual(delivered[1].filter(ev=>ev.topic==="session-handoff"),[handoff]);
  assert.equal(delivered[1].at(-1).seq,599);
  assert.ok(delivered[1].length<=256);
});

test("slow event refreshes coalesce trailing work and disposal drops queued reads", async () => {
  const gate = deferred(), batches = [];
  const sync = createCoalescedSseSync(async batch => {
    batches.push(batch.events.map(e => e.seq));
    await gate.promise;
  });
  for (let seq = 1; seq <= 5; seq++) {
    sync.push({topic:"turn",seq});
    sync.flushNow();
  }
  assert.deepEqual(batches, [[1]]);
  gate.resolve();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(batches, [[1],[2,3,4,5]]);
  sync.push({topic:"turn",seq:6});
  sync.dispose();
  sync.push({topic:"turn",seq:7});
  sync.flushNow();
  assert.equal(batches.length,2);
});

for (const delayed of ["draft-models", "models", "attention-queue"]) {
  test("late " + delayed + " cannot replace the selected project, session or rail", async () => {
    const entered = deferred();
    const release = deferred();
    const store = createWorkbenchStore();
    const drafts = createDraftStore();
    const calls = [];
    const client = createScopedRpcClient(async (action, {project, chat, args}) => {
      const op = args?.action || action;
      calls.push([project, op]);
      if (project === "old" && op === delayed) {
        entered.resolve();
        await release.promise; // Transport can complete after cancellation.
      }
      if (op === "open") return {id:project, chats: project === "old" && delayed === "draft-models" ? [] : [{id:project+"-chat"}]};
      if (op === "conversation") return {id:chat,project};
      if (op === "blind-vault") return {lockedPaths:[project]};
      return {ok:true, project, items:[project]};
    });
    const loader = createWorkbenchLoader(client, store, drafts);
    const obsolete = loader.open("old");
    await entered.promise;
    await loader.open("current");
    const before = store.getSnapshot();
    release.resolve();
    await obsolete;
    await loader.loadSession("old", "old-chat");
    await loader.loadRail("old", "old-chat");
    assert.equal(store.getSnapshot(), before);
    assert.equal(before.activeProject.id, "current");
    assert.equal(before.session.id, "current-chat");
    assert.equal(before.railSnap.project, "current");
    assert.equal(before.attentionQueue.project, "current");
    assert.deepEqual(before.sealedPaths, ["current"]);
    const count = calls.length;
    await loader.open("current", "current-chat", true);
    assert.equal(calls.slice(count).filter(([,op]) => op === "open").length, 0);
    assert.equal(calls.slice(count).filter(([,op]) => op === "conversation").length, 1);
  });
}

test("a second chat cannot inherit the previous chat's rail on a failed refresh", async () => {
  const store = createWorkbenchStore();
  let fail = false;
  const client = createScopedRpcClient(async (op, {chat, args}) => {
    if (op === "open") return {id:"p", chats:[{id:"a"},{id:"b"}]};
    if (op === "conversation") return {id:chat,project:"p"};
    if (args?.action === "snapshot" && fail) throw new Error("offline");
    return {ok:true, chat:args?.chat};
  });
  const loader = createWorkbenchLoader(client, store, createDraftStore());
  await loader.open("p","a");
  assert.equal(store.getSnapshot().railSnap.chat, "a");
  fail = true;
  await loader.open("p","b",true);
  assert.equal(store.getSnapshot().session.id, "b");
  assert.equal(store.getSnapshot().railSnap, null);
  assert.deepEqual(store.getSnapshot().attentionQueue.items, []);
});

test("verified conversation is readable during a failed model read and retry does not reread it", async () => {
  const entered = deferred(), release = deferred();
  let reads = 0, catalogs = 0;
  const store = createWorkbenchStore();
  const client = createScopedRpcClient(async (action, { chat }) => {
    if (action === "open") return { id: "p", chats: [{id:"b"}] };
    if (action === "conversation") { reads++; return {project:"p", id:chat, messages:["verified"]}; }
    if (action === "models" && ++catalogs === 1) {
      entered.resolve(); await release.promise; throw new Error("offline");
    }
    return {version:"v2", items:[{id:"m"}]};
  });
  const loader = createWorkbenchLoader(client, store, createDraftStore());
  const load = loader.open("p","b");
  await entered.promise;
  assert.deepEqual(store.getSnapshot().session?.messages, ["verified"]);
  assert.equal(store.getSnapshot().catalog, null);
  release.resolve(); await load;
  assert.equal(store.getSnapshot().catalog.error, true);
  await loader.retryCatalog();
  assert.equal(store.getSnapshot().catalog.version, "v2");
  assert.equal(reads, 1);
});

test("a late failed catalog cannot overwrite a later visit to the same chat", async () => {
  const store = createWorkbenchStore(), entered = deferred(), release = deferred();
  let aReads = 0;
  const client = createScopedRpcClient(async (op, { chat }) => {
    if (op === "open") return { id: "p", chats: [{id:"a"},{id:"b"}] };
    if (op === "conversation") return { id: chat, project: "p" };
    if (op === "models" && chat === "a" && ++aReads === 1) {
      entered.resolve(); await release.promise; throw new Error("obsolete");
    }
    return { version: chat + aReads, items: [] };
  });
  const loader = createWorkbenchLoader(client, store, createDraftStore());
  const first = loader.open("p","a");
  await entered.promise;
  await loader.open("p","b",true);
  await loader.open("p","a",true);
  const latest = store.getSnapshot();
  release.resolve(); await first;
  assert.equal(store.getSnapshot(), latest);
  assert.equal(latest.catalog.version, "a2");
  assert.equal(latest.session.id, "a");
});

test("an empty project uses its draft catalog and a mismatched session cannot publish", async () => {
  const store = createWorkbenchStore(), ops = [];
  const client = createScopedRpcClient(async (op,{project}) => {
    ops.push(op);
    if (op === "open") return {id:project,chats:project==="empty"?[]:[{id:"b"}]};
    if (op === "conversation") return {id:"b",project:"another"};
    return {version:"draft",items:[]};
  });
  const loader = createWorkbenchLoader(client,store,createDraftStore());
  await loader.open("empty");
  assert.equal(store.getSnapshot().catalog.version,"draft");
  await loader.open("p","b");
  assert.equal(store.getSnapshot().catalog.retry,"session");
  assert.equal(store.getSnapshot().session,null);
  assert.equal(ops.includes("models"),false);
});

test("a projectless conversation cannot authorize reads for a duplicated chat id",async()=>{
  const store=createWorkbenchStore(),calls=[];
  const loader=createWorkbenchLoader(createScopedRpcClient(async op=>{
    calls.push(op);
    if(op==="open")return {id:"p",chats:[{id:"same"}]};
    if(op==="conversation")return {id:"same",messages:["another project"]};
    return {};
  }),store,createDraftStore());
  await loader.open("p","same");
  assert.equal(store.getSnapshot().session,null);
  assert.deepEqual(calls,["open","conversation"]);
});

test("the sidebar follows the backend's string and null job statuses",async()=>{
  const store=createWorkbenchStore();
  let active="queued";
  const loader=createWorkbenchLoader(createScopedRpcClient(async op=>{
    if(op==="open")return {id:"p",chats:[{id:"c",active:0}]};
    if(op==="conversation")return {id:"c",project:"p",active};
    return {version:"v",items:[]};
  }),store,createDraftStore());
  await loader.open("p","c");
  for(active of ["queued","sent","unknown",null]){
    await loader.loadSession("p","c");
    assert.equal(store.getSnapshot().activeProject.chats[0].active,active);
  }
});

test("a failed session refresh must reauthorize the conversation before restoring model actions", async () => {
  const store = createWorkbenchStore(), ops = [];
  let denied = false;
  const client = createScopedRpcClient(async (op, {chat}) => {
    ops.push(op);
    if (op === "open") return {id:"p",chats:[{id:"a"}]};
    if (op === "conversation") {
      if (denied) throw Error("denied");
      return {id:chat,project:"p"};
    }
    return {version:"v1",items:[]};
  });
  const loader = createWorkbenchLoader(client,store,createDraftStore());
  await loader.open("p","a");
  denied = true;
  await loader.loadSession("p","a");
  assert.equal(store.getSnapshot().session,null);
  assert.equal(store.getSnapshot().catalog.retry,"session");
  denied = false;
  ops.length = 0;
  await loader.retryCatalog();
  assert.deepEqual(ops.slice(0,2),["conversation","models"]);
  assert.equal(store.getSnapshot().catalog.version,"v1");
});

test("unmount cancels an outstanding catalog even when transport finishes later", async () => {
  const entered = deferred(), release = deferred(), store = createWorkbenchStore();
  let signal;
  const client = createScopedRpcClient(async (op,{chat},s) => {
    if (op === "open") return {id:"p",chats:[{id:"a"}]};
    if (op === "conversation") return {id:chat,project:"p"};
    if (op === "models") {signal=s; entered.resolve(); await release.promise;}
    return {version:"v1",items:[]};
  });
  const loader = createWorkbenchLoader(client,store,createDraftStore());
  const load = loader.open("p","a");
  await entered.promise;
  const before = store.getSnapshot();
  loader.dispose();
  assert.equal(signal.aborted,true);
  release.resolve(); await load;
  assert.equal(store.getSnapshot(),before);
});
