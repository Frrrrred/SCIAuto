import test from "node:test";
import assert from "node:assert/strict";
import { ChatState } from "./ui/chat-state.mjs";
import {readFileSync} from "node:fs";

const app=readFileSync(new URL("./ui/app.js",import.meta.url),"utf8");
function section(source,start,end){return source.slice(source.indexOf(start),source.indexOf(end,source.indexOf(start)));}

test("out-of-order conversation reads share the newest title and messages for one project",async()=>{
  const {read,reset,update}=Function(section(app,"let conversationReads=","function request(")
    +section(app,"function updateConversation(","function useView(")
    +"return {read:orderedConversation,reset:()=>conversationReads=new Map(),update:updateConversation}")();
  const p={project:"p",chat:"c"}, other={project:"q",chat:"c"};
  const begin=scope=>{let resolve;const value=read(scope,()=>new Promise(done=>resolve=done));return {value,finish:v=>resolve(v)};};
  const a=begin(p),b=begin(p),c=begin(other);await Promise.resolve();
  const latest={id:"c",project:"p",title:"new",messages:["new"]};b.finish(latest);a.finish({title:"old"});c.finish({title:"other"});
  assert.deepEqual(await a.value,await b.value);assert.equal((await c.value).title,"other");
  const view=update({project:{id:"p"},session:{id:"c"},nav:{tasks:[{id:"c",project:"p"},{id:"c",project:"q",title:"other"}]}},await a.value);
  assert.deepEqual(view.session.messages,["new"]);assert.deepEqual(view.nav.tasks.map(t=>t.title),["new","other"]);
  const old=begin(p);await Promise.resolve();reset();old.finish({title:"old"});
  await assert.rejects(old.value,{name:"AbortError"});
});

test("tray retries temporary failures and acknowledges handled quit only",async()=>{
  const listen=Function(section(app,"async function listenForTray(","function updateConversation(")+"return listenForTray")();
  const ctrl=new AbortController(), seen=[], delays=[];
  const events=[new TypeError("transient"),{}, {action:"quit",id:2},{action:"quit",id:2},Object.assign(Error(),{status:403})];
  let quits=0;
  await listen(ctrl.signal,async ack=>{seen.push(ack);const e=events.shift();if(e instanceof Error)throw e;return e;},async()=>quits++,ms=>delays.push(ms));
  assert.equal(quits,1);assert.deepEqual(seen,[0,0,0,2,2]);assert.deepEqual(delays,[150]);
  await listen(ctrl.signal,async()=>{ctrl.abort();return {action:"quit",id:3};},()=>assert.fail("closed page processed quit"));
});

test("custom workstation result displays the verified exit code or unknown",async()=>{
  const sub=readFileSync(new URL("./ui/subagents.in.js",import.meta.url),"utf8");
  const block=sub.match(/async function remoteResult\(op,value\)\{[\s\S]*?\n\}/)[0];
  const result=Function(block+";return remoteResult")();
  for (const code of [0,7,-2])assert.match(await result("run-command",{exitCode:code}),new RegExp("exit "+code+"$"));
  for(const value of [{},{exitCode:null}])assert.match(await result("run-command",value),/退出码未知/);
  assert.match(await result("run",{result:{statistics:{rows:2,total:4}}}),/2 行/);
});

function setup(reader = false, active = null) {
  const initial = {id: "c", project: "p", active};
  const catalog = {items: [{id:"a",label:"A"},{id:"b",label:"B"}], version:"v"};
  const calls = [], histories = [], callbacks = [];
  const routes = {models: () => catalog, choose: x => ({model:x.model, label:"A"}),
    send: () => ({status:"done"}), conversation: () => ({...initial,model:"a",messages:["saved"]})};
  function request(route, args) { calls.push([route,args]); return routes[route](args); }
  const state = new ChatState(initial,reader,request,()=>callbacks.push(1),x=>histories.push(x));
  return {state, routes, calls, callbacks, histories};
}

test("model selection acknowledges only the requested model, even if it was already selected", async () => {
  const {state,routes,calls} = setup();
  assert.equal(await state.choose(""),false);
  assert.deepEqual(calls,[]);
  await state.models();
  assert.equal(await state.choose("a"),true);
  const previous = state.session;
  routes.choose = () => { throw Error("模型服务不可用"); };
  assert.equal(await state.choose("a"),false);
  assert.equal(state.status,"模型服务不可用");
  for (const receipt of [undefined,{}, {model:"b",label:"B"}]) {
    routes.choose = () => receipt;
    assert.equal(await state.choose("a"),false);
    assert.match(state.status,/未确认/);
    assert.equal(state.session,previous);
  }
});

test("disabled and pending model selections keep the picker open without sending duplicate requests", async () => {
  const reader = setup(true);
  assert.equal(await reader.state.choose("a"),false);
  assert.deepEqual(reader.calls,[]);
  const {state,routes,calls} = setup();
  await state.models();
  let finish;
  routes.choose = () => new Promise(resolve => { finish = resolve; });
  const pending = state.choose("b");
  assert.equal(await state.choose("a"),false);
  assert.equal(calls.filter(([op]) => op==="choose").length,1);
  finish({model:"b",label:"B"});
  assert.equal(await pending,true);
  assert.equal(state.session.model,"b");
});

test("model selection waits for reconciled effort to be saved successfully", async () => {
  const {state,routes} = setup();
  await state.models();
  state.catalog.items[1].supportsEffort = false;
  state.session.options = {effort:"xhigh"};
  routes.options = () => { throw Error("保存会话选项失败"); };
  assert.equal(await state.choose("b"),false);
  assert.equal(state.status,"保存会话选项失败");
  routes.options = () => ({model:"a"});
  assert.equal(await state.choose("b"),false);
  routes.options = ({options}) => ({options});
  assert.equal(await state.choose("b"),true);
  assert.equal(state.session.options.effort,"default");
});

test("a retired selection explains the disabled send and choosing a published model clears it", async () => {
  const {state,routes,calls} = setup();
  state.session.model = "retired";
  assert.equal(state.status,"");
  await state.models();
  assert.equal(state.available("draft"),false);
  assert.match(state.status,/所选模型.*不可用.*重新选择/);
  assert.equal(calls.some(([name])=>name==="send"),false);
  await state.choose("b");
  assert.equal(state.status,"");
  assert.equal(state.available("draft"),true);
  routes.models=()=>{throw Error("无法读取目录");};
  await state.models();
  assert.equal(state.status,"无法读取目录");
});

test("compact uses only local history and preserves the draft if attachments are present",async()=>{
  const {state,routes,calls}=setup();
  let clears=0;
  routes["compact-chat"]=()=>({turns:["x"]});
  await state.send("/compact",()=>clears++,["file"]);
  assert.match(state.notice,/附件/);
  await state.send("/compact",()=>clears++);
  assert.equal(clears,1);
  assert.deepEqual(calls.map(([route])=>route),["compact-chat","conversation"]);
  assert.equal(setup(true).state.available("/compact"),false);
});

test("goal command keeps its intent through a lost response and stops the active goal",async()=>{
  const {state,routes,calls}=setup();
  state.start();
  try{
    await state.models();
    await state.choose("a");
    const files=[{path:"observations.csv",ticket:"synthetic"}];
    await state.send("/goal",()=>assert.fail(),files);
    assert.match(state.status,/完成条件/);
    routes["start-goal"]=()=>{throw Error("回执中断");};
    await state.send("/goal 检查产物",()=>assert.fail(),files);
    routes["start-goal"]=()=>({status:"accepted"});
    routes.conversation=()=>({id:"c",project:"p",model:"a",goals:[{id:"g",status:"running"}]});
    let cleared=0;
    await state.send("/goal 检查产物",()=>cleared++,files);
    const sent=calls.filter(([name])=>name==="start-goal");
    assert.equal(sent.length,2);
    assert.deepEqual(sent[0][1],sent[1][1]);
    assert.deepEqual(sent[0][1].files,files);
    assert.equal(cleared,1);
    assert.equal(state.available("其他请求"),false);
    routes["stop-goal"]=()=>({});
    await state.send("/goal stop",()=>assert.fail());
    assert.deepEqual(calls.at(-2),["stop-goal",{project:"p",chat:"c",goal:"g"}]);
    assert.equal(calls.some(([name])=>name==="send"),false);
  }finally{state.stop();}
});

test("attachment sends require options and retain the exact staged receipt",async()=>{
  const {state,calls,routes}=setup();
  const attachments=[{id:"receipt",sha256:"f".repeat(64)}];
  let cleared=0;
  state.start();await state.models();await state.choose("a");
  await state.send("measurement",()=>cleared++,attachments);
  assert.equal(cleared,0);assert.match(state.notice,/附件和草稿已保留/);
  assert.equal(calls.filter(([op])=>op==="send"||op==="send-turn").length,0);
  state.session.options={mode:"solo"};routes["send-turn"]=()=>({status:"done"});
  await state.send("measurement",()=>cleared++,attachments);
  assert.deepEqual(calls.find(([op])=>op==="send-turn")[1].files,attachments);
  assert.equal(cleared,1);state.stop();
});

test("published selection, one in-flight send and confirmed history", async () => {
  const {state,calls,histories,routes} = setup();
  state.start(); await state.models();
  assert.equal(state.available("x"),false);
  await state.choose("a"); assert.equal(state.session.label,"A");
  assert.deepEqual(calls.at(-1), ["choose",{project:"p",chat:"c",version:"v",model:"a"}]);
  assert.equal(state.available("  "),false);
  assert.equal(state.available("文本"),true);
  let release, cleared = 0;
  routes.send = () => new Promise(resolve => {release=resolve;});
  const sending = state.send("文本",()=>cleared++);
  await state.send("文本",()=>cleared++);
  assert.equal(state.status,"等待模型回复…"); assert.equal(state.disabled,true);
  assert.equal(calls.filter(([r])=>r==="send").length,1);
  const args=calls.at(-1)[1]; assert.match(args.intent,/^[a-f0-9]{32}$/);
  assert.deepEqual(args,{project:"p",chat:"c",version:"v",model:"a",prompt:"文本",intent:args.intent});
  release({status:"done"}); await sending;
  assert.equal(state.status,""); assert.equal(cleared,1); assert.deepEqual(histories[0].messages,["saved"]);
  state.stop();
});

test("uncertain transport retains intent and different drafts get fresh IDs", async () => {
  const {state,routes,calls}=setup(); state.start(); await state.models(); await state.choose("b");
  routes.send=()=>{throw Error("断线");};
  const noClear=()=>assert.fail("unconfirmed");
  await state.send("x",noClear); const key=calls.at(-1)[1].intent; assert.equal(state.status,"断线");
  await state.send("x",noClear); assert.equal(calls.at(-1)[1].intent,key);
  assert.notEqual(state.intentFor("a","x"),key); assert.notEqual(state.intentFor("b","y"),key);
  routes.send=()=>({status:"unknown"});
  routes.conversation=()=>({...state.session,active:"unknown"});
  await state.send("x",noClear); assert.equal(state.disabled,true); assert.match(state.status,/未确认/);
  state.stop();
});

test("a confirmed context rejection displays its notice and preserves the draft", async () => {
  const {state, routes} = setup();
  state.start();
  try {
    await state.models();
    await state.choose("a");
    const notice = "模型服务报告本轮超过上下文窗口。";
    routes.send = () => ({status: "failed", notice});
    let cleared = 0;
    await state.send("合成草稿", () => cleared++);
    assert.equal(state.status, notice);
    assert.equal(cleared, 0);
    routes.send = () => ({status: "failed"});
    await state.send("另一份草稿", () => cleared++);
    assert.equal(state.status, "本轮未完成，草稿已保留。");
    assert.equal(cleared, 0);
  } finally {
    state.stop();
  }
});

test("late catalogue and revoked reader cannot enable sending",async()=>{
  const {state,routes,callbacks}=setup(); state.start(); await state.models();
  let release; routes.models=()=>new Promise(resolve=>{release=resolve;});
  const old=state.models();
  routes.models=()=>{throw Error("目录失联");};
  await state.models(); release({items:[{id:"stale"}]}); await old;
  assert.equal(state.status,"目录失联"); assert.deepEqual(state.catalog.items,[]);
  state.stop(); const before=callbacks.length; state.notify(); assert.equal(callbacks.length,before);
  const reader=setup(true); reader.state.start(); await reader.state.choose("a");
  await reader.state.send("x",()=>assert.fail()); assert.equal(reader.calls.length,0);
  reader.state.stop();
});

test("refresh of an active conversation only reads until the committed history appears",async()=>{
  const {state,routes,calls,histories}=setup(false,"queued");
  state.start(); assert.equal(state.status,"任务已排队");
  routes.conversation=()=>{throw Error("读取失败");}; await state.poll();
  assert.equal(state.status,"读取失败"); assert.equal(histories.length,0);
  routes.conversation=()=>({model:"a",active:null,messages:["persisted"]});
  await state.poll(); assert.deepEqual(histories.at(-1).messages,["persisted"]);
  state.stop(); await state.read(); assert.equal(histories.length,1);
  assert.ok(!calls.some(([r])=>r==="send"));
});

test("a route rejected before reservation releases the draft intent and previews the changed target",async()=>{
  const {state,routes,calls}=setup();
  let target="a", sent=[];
  state.session={...state.session,model:"a",routingStage:"balanced"};
  routes.models=()=>({items:[{id:"a"},{id:"b"}],version:"v",recommendations:{balanced:{model:target}}});
  routes.send=({model})=>{
    if(target==="a"){
      target="b";throw Object.assign(Error("changed"),{code:"route_changed"});
    }
    sent.push(model);return {status:"done"};
  };
  routes["choose-stage"]=({model})=>({model,label:model,routingStage:"balanced"});
  await state.models();
  await state.send("draft",()=>{});
  assert.equal(state.intent,null);
  await state.send("draft",()=>{});
  assert.equal(state.session.model,"b");
  assert.deepEqual(sent,[]);
  await state.send("draft",()=>{});
  assert.deepEqual(sent,["b"]);
});
