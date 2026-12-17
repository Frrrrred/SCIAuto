import test from "node:test";
import assert from "node:assert/strict";
import { h, loadShell, mount } from "./tests/shell_dom.mjs";
import { createWorkbenchStore } from "./open_shell/store/workbench-store.js";
import { createDraftStore } from "./open_shell/store/draft-store.js";
import { createScopedRpcClient } from "./open_shell/api/rpc-client.js";
import { createWorkbenchLoader } from "./open_shell/api/workbench-loader.js";
import { subscribeSession } from "./open_shell/api/sse-sync.js";

const scope = { project:"p", id:"c" };
const failed = {status:"failed",label:"执行失败",job:"j",raw:"failed",running:false,needsAttention:true};
const approval = {...failed,status:"awaiting_human",label:"待审批",raw:"sent"};
const running = {...failed,status:"running",label:"运行中",raw:"sent",running:true,needsAttention:false};

test("legacy selection and unread flags are not execution evidence",async()=>{
  const {taskState}=await import("./open_shell/store/task-state.js");
  for (const [active,status] of [[undefined,"idle"],["queued","queued"],["unknown","unknown"],
    ["new-state","unknown"],[1,"running"],["sent","running"]]) {
    const value=taskState({active,selected:true,unread:1});
    assert.equal(value.status,status);
    assert.equal(value.running,status==="running");
  }
  assert.deepEqual(taskState({active:1,taskState:approval}),approval);
  assert.equal(taskState({taskState:{status:"unknown",running:true}}).running,false);
});

test("refreshing a completed conversation updates the sidebar even when both active flags are null",async()=>{
  const store=createWorkbenchStore();
  const client=createScopedRpcClient(async op=>{
    if (op==="open") return {id:"p",chats:[{id:"c",active:null,taskState:{status:"idle"}}]};
    if (op==="conversation") return {...scope,active:null,messages:[],taskState:failed};
    return {version:"v",items:[]};
  });
  await createWorkbenchLoader(client,store,createDraftStore()).open("p","c");
  assert.deepEqual(store.getSnapshot().activeProject.chats[0].taskState,failed);
});

test("preview updates the actual grant and its sidebar row without changing other chats",async t=>{
  const sibling={id:"other",taskState:failed};
  const store=createWorkbenchStore({activeProject:{id:"p",chats:[{id:"c",taskState:running},sibling]},
      session:{...scope,active:"sent",stopId:"j",taskState:running,preview:{prompt:"Q",text:""}}});
  let next;
  const close=subscribeSession({project:"p",chat:"c",store,loader:{matches:()=>true},
    subscribe(_,cb){ next=cb; },request:async()=>({...scope,active:"sent",stopId:"j",taskState:approval,
      preview:{prompt:"Q",text:"partial"}})});
  t.after(close);
  await next({project:"p",chat:"c",topic:"turn-preview"});
  const {session,activeProject}=store.getSnapshot();
  assert.deepEqual(session.taskState,approval);
  assert.deepEqual(activeProject.chats[0].taskState,approval);
  assert.deepEqual(activeProject.chats[1],sibling);
});

test("a late full read cannot overwrite the newer approval phase of the same stream",async()=>{
  const store=createWorkbenchStore();
  const snapshot={...scope,active:"sent",stopId:"j",messages:[],taskState:running,preview:{prompt:"Q",text:"x"}};
  let reply=snapshot;
  const client=createScopedRpcClient(async op=>{
    if (op==="open") return {id:"p",chats:[{id:"c"}]};
    if (op==="conversation") return reply;
    return {version:"v",items:[]};
  });
  const loader=createWorkbenchLoader(client,store,createDraftStore());
  await loader.open("p","c");
  const slow=Promise.withResolvers();
  reply=slow.promise;
  const refresh=loader.loadSession("p","c");
  store.patch({session:{...snapshot,taskState:approval,preview:{prompt:"Q",text:"xyz"}}});
  slow.resolve({...snapshot,preview:{prompt:"Q",text:"xy"}});
  await refresh;
  const {session,activeProject}=store.getSnapshot();
  assert.equal(session.preview.text,"xyz");
  assert.equal(session.taskState.status,"awaiting_human");
  assert.deepEqual(activeProject.chats[0].taskState,approval);
});

test("a terminal update without preview text still retires a queued sidebar row",async t=>{
  const queued={...running,status:"queued",raw:"queued",running:false,label:"排队中"};
  const store=createWorkbenchStore({activeProject:{id:"p",chats:[{id:"c",taskState:queued}]},
    session:{...scope,active:"queued",stopId:null,taskState:queued,preview:null}});
  let callback,reads=0;
  const close=subscribeSession({project:"p",chat:"c",store,
    loader:{matches:()=>true,loadSession(){ reads++; }},
    subscribe(_,cb){callback=cb;},request:async()=>({...scope,active:null,stopId:null,taskState:failed,preview:null})});
  t.after(close);
  await callback({project:"p",chat:"c",topic:"turn-preview"});
  assert.equal(store.getSnapshot().activeProject.chats[0].taskState.status,"failed");
  assert.equal(reads,1);
});

test("an unsuccessful first request remains visible and waiting no longer says it is streaming",async t=>{
  const [{ConversationWorkspace}]=await loadShell("workspaces/conversation-workspace.js");
  const ui=mount(t);
  const render=session=>ui.root.render(h(ConversationWorkspace,{activeProject:{id:"p"},session:{...scope,messages:[],...session}}));
  render({taskState:failed});
  assert.match(ui.box.textContent,/执行失败/);
  assert.equal(ui.find("data-hero-greeting","true"),undefined);
  render({taskState:approval,active:"sent",preview:{prompt:"Q",text:"partial"}});
  assert.match(ui.box.textContent,/待审批/);
  assert.doesNotMatch(ui.box.textContent,/正在输出|等待模型输出/);
  render({taskState:{...failed,status:"unknown",label:"状态待核对"},active:"unknown",preview:{prompt:"obsolete",text:"ghost"}});
  assert.match(ui.box.textContent,/上次请求没有收到完整回复/);
  assert.doesNotMatch(ui.box.textContent,/ghost|正在输出/);
});

test("a previous grant blocks a new send but never displays a release action or an old preview",async t=>{
  const [{ConversationWorkspace}]=await loadShell("workspaces/conversation-workspace.js");
  const ui=mount(t);
  const session={...scope,active:"unknown",stopId:null,messages:[],preview:{prompt:"private-draft",text:"private-text"},
    taskState:{status:"unknown",raw:"unknown",job:null,label:"旧授权任务待核对",reason:"previous_grant"}};
  ui.root.render(h(ConversationWorkspace,{activeProject:{id:"p"},session,onReleaseUnconfirmed(){}}));
  assert.match(ui.box.textContent,/旧授权任务待核对/);
  assert.match(ui.box.textContent,/刷新任务状态/);
  assert.doesNotMatch(ui.box.textContent,/解除本地占用|上次请求没有收到完整回复|private-/);
});
