import test from "node:test";
import assert from "node:assert/strict";
import {createScopedRpcClient} from "./open_shell/api/rpc-client.js";
import {createWorkbenchLoader} from "./open_shell/api/workbench-loader.js";
import {createWorkbenchStore} from "./open_shell/store/workbench-store.js";
import {createDraftStore} from "./open_shell/store/draft-store.js";

const chat = {project:"p", id:"c", active:"sent", stopId:"job", messages:[],
  preview:{prompt:"研究目标",text:"一"}, actor:"a", generation:1};

async function fixture(initial=chat) {
  const store = createWorkbenchStore();
  let snapshot = initial;
  const client = createScopedRpcClient(async (op,{chat:id}) => {
    if (op==="open") return {id:"p", chats:[{id:"c"},{id:"other"}]};
    if (op==="conversation") return id==="other" ? {id,project:"p",messages:[]} : snapshot;
    return {version:"v",items:[]};
  });
  const loader = createWorkbenchLoader(client,store,createDraftStore());
  await loader.open("p","c");
  const current = () => store.getSnapshot().session;
  const push = patch => store.patch({session:{...current(),...patch}});
  function start() {
    let resolve, reject;
    snapshot = new Promise((yes,no) => {resolve=yes; reject=no;});
    const done = loader.loadSession("p","c");
    return {done,resolve,reject};
  }
  return {store,loader,current,push,start};
}

test("an older conversation read cannot roll back a newer preview for the same live job",async()=>{
  const {current,push,start} = await fixture();
  const read = start();
  const preview = {prompt:"研究目标",text:"一二三",steps:[{step:1,status:"running"}]};
  push({preview});
  read.resolve({...chat,preview:{...chat.preview,text:"一二"},title:"新标题"});
  await read.done;
  assert.deepEqual(current().preview,preview);
  assert.equal(current().title,"新标题");
});

test("a longer fresh snapshot, the terminal state and a change of grant or job always win",async()=>{
  for (const patch of [{preview:{...chat.preview,text:"一二三四"}},{active:null,stopId:null,preview:null},
    {active:"unknown",stopId:null,preview:null},{stopId:"new"},{generation:2},{actor:"b"},
    {preview:null},{preview:{prompt:"other",text:"一"}},{preview:{prompt:"研究目标"}}]) {
    const {current,push,start} = await fixture();
    const read = start();
    push({preview:{...chat.preview,text:"一二三"}});
    read.resolve({...chat,...patch});
    await read.done;
    assert.deepEqual(current(),{...chat,...patch});
  }
});

test("temporary refresh errors preserve verified live progress and require a catalog retry",async()=>{
  for (const error of [new TypeError("Failed to fetch"),Object.assign(Error("offline"),{transportFailure:true}),
                       Object.assign(Error("timeout"),{status:504})]) {
    const {store,current,push,start} = await fixture();
    const read = start();
    push({preview:{...chat.preview,text:"一二三"}});
    read.reject(error);
    await read.done;
    assert.equal(current()?.preview.text,"一二三");
    assert.equal(store.getSnapshot().catalog.retry,"session");
  }
});

test("revocation, expiration and unauthorized project changes clear the preview",async()=>{
  for (const status of [401,403,404]) {
    const {current,start} = await fixture();
    const read = start();
    read.reject(Object.assign(Error("denied"),{status,transportFailure:true}));
    await read.done;
    assert.equal(current(),null);
  }
  const {current,start,loader} = await fixture();
  const read = start();
  await loader.open("p","other",true);
  read.reject(new TypeError("Failed to fetch"));
  await read.done;
  assert.equal(current().id,"other");
  assert.equal(current().preview,undefined);
});

test("a stale active snapshot cannot restore an ended or replaced stream",async()=>{
  for (const end of [{active:null,stopId:null,preview:null},{active:"unknown",stopId:null,preview:null},
    {active:"sent",stopId:"replacement",preview:{prompt:"new",text:"fresh"}}]) {
    const {current,push,start} = await fixture();
    const read = start();
    push(end);
    const latest = current();
    read.resolve(chat);
    await read.done;
    assert.equal(current(),latest);
  }
});

test("offline pending prompts stay scoped to the original authorized selection",async()=>{
  const idle = {...chat,active:null,stopId:null,preview:null};
  const {current,store,start} = await fixture(idle);
  store.patch({outgoing:{"p::c":{project:"p",chat:"c",prompt:"next"}}});
  const first = start();
  first.reject(Object.assign(Error("offline"),{transportFailure:true}));
  await first.done;
  assert.equal(current(),idle);
  const expired = start();
  expired.reject(Object.assign(Error("expired"),{code:"window_session_expired",transportFailure:true}));
  await expired.done;
  assert.equal(current(),null);
});

test("newer tool metadata survives a snapshot with identical body for the same turn",async()=>{
  const {current,push,start} = await fixture();
  const read = start();
  const preview = {...chat.preview,elapsedMs:575,steps:[{step:2,status:"waiting"}]};
  push({preview});
  read.resolve({...chat,preview:{...chat.preview,elapsedMs:300}});
  await read.done;
  assert.equal(current().preview,preview);
});
