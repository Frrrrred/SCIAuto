import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ ProjectFilesInspector }, { dispatchWorkbenchPrompt }] =
  await loadShell("components/files-workstation.js", "api/turn-submit.js");
const cp = { id:"one", chatId:"c", turnId:"t", fileCount:2, label:"原稿", createdAt:"2025-01-01" };
const other = { ...cp, id:"two", turnId:"u" };
const list = { checkpoints:[cp, other], forks:[] };
const plan = ({ chat, checkpointId, mode }) => ({
  chatId:chat, checkpointId, mode, applicable:true, confirmation:checkpointId + "/" + mode,
  filesToRestore:mode==="chat_only"?[]:["abc.tex"], filesToRemove:mode==="chat_only"?[]:["old.tex"], skippedBlindLockedFiles:["hidden.md"],
  irreversibleExternalEffects:[{ kind:"published" }], chatAffected:mode !== "artifacts_only",
  artifactsAffected:mode !== "chat_only", turnsToHide:mode==="artifacts_only"?[]:["t2"],
  notebooksAffected:mode==="chat_only"?0:1, figuresAffected:mode==="chat_only"?0:2,
  harnessStateAffected:false,
});
const receipt = ({ chat, checkpointId, mode }) => ({
  activeChat:chat, checkpointId, mode, forkId:"f", restoredFiles:mode==="chat_only"?[]:["abc.tex"],
  removedFiles:mode==="chat_only"?[]:["old.tex"], cleanupPending:[],
});
const choose = "选择要恢复的时间点快照", range = "选择原子回退范围", apply = "确认执行原子回退";
const settle = async () => { await tick(); await tick(); };

async function open(t, overrides = {}, props = {}) {
  const { root, box, find } = mount(t), calls = [], refreshed = [];
  const handlers = { list:() => list, preview:plan, apply:receipt, ...overrides };
  const request = async (route, body) => {
    if (route === "members") return { items:[] };
    assert.equal(route, "lab-resources");
    assert.equal(body.project, "p");
    const op = body.op.replace(/^r12-rewind-/, "");
    calls.push([op, body.args]);
    return handlers[op](body.args);
  };
  const render = values => root.render(h(ProjectFilesInspector, {
    project:{id:"p"}, session:{id:"c"}, writable:true, request, onRewound:r => refreshed.push(r), ...props, ...values,
  }));
  const button = label => box.all().find(n => n.tagName === "BUTTON" && n.textContent.includes(label));
  const click = async label => { button(label).fire("click"); await settle(); };
  const select = async (name,value) => {
    const node = find("aria-label",name);
    assert.ok(node,name);
    node.value = value;
    node.fire("change");
    await settle();
  };
  render();
  await settle();
  if (!props.rewindTarget) await click("历史快照");
  return { box, button, select, click, calls, render, refreshed, find, handlers };
}

test("slash command and turn navigation enter history, match one exact turn and never write", async t => {
  const s = {sendingKeys:[]};
  const store = {getSnapshot:()=>s, patch:p=>Object.assign(s, typeof p === "function" ? p(s) : p)};
  await dispatchWorkbenchPrompt({curPid:"p",curCid:"c",rawText:"/rewind",draftStore:{},store});
  assert.deepEqual(s.rewindTarget,{project:"p",chat:"c",turn:""});
  const taken = [];
  const v = await open(t, {}, {rewindTarget:{...s.rewindTarget,turn:"u"},onRewindHandled:x=>taken.push(x)});
  assert.deepEqual(v.calls.map(c=>c[0]),["list","preview"]);
  assert.equal(v.calls[0][1].summaryOnly,true);
  assert.equal(v.calls[1][1].checkpointId,"two");
  assert.equal(taken.length,1);
  assert.ok(v.button(apply));
  v.render({rewindTarget:{project:"p",chat:"c",turn:"unknown"}});
  await settle();
  assert.match(v.box.textContent,/没有匹配/);
  assert.equal(v.button(apply),undefined);
  v.handlers.list = () => ({...list,checkpoints:[cp,{...other,turnId:"t"}]});
  v.render({rewindTarget:{project:"p",chat:"c",turn:"t"}});
  await settle();
  assert.match(v.box.textContent,/多个/);
  assert.equal(v.calls.filter(c=>c[0]==="preview").length,1);
});

test("late preview cannot replace the current impact or its single-use confirmation", async t => {
  const slow = Promise.withResolvers(), write = Promise.withResolvers();
  const v = await open(t,{preview:a=>a.mode==="full_atomic"?slow.promise:plan(a),apply:()=>write.promise});
  await v.select(choose,"one");
  await v.select(range,"artifacts_only");
  slow.resolve({...plan(v.calls[1][1]),filesToRestore:["stale"]});
  await settle();
  assert.doesNotMatch(v.box.textContent,/stale/);
  assert.match(v.box.textContent,/abc.tex/);
  assert.match(v.box.textContent,/old.tex/);
  assert.match(v.box.textContent,/hidden.md/);
  assert.match(v.box.textContent,/不可撤销/);
  assert.doesNotMatch(v.box.textContent,/正在预演/);
  const action = v.button(apply);
  action.fire("click"); action.fire("click");
  await settle();
  const writes = v.calls.filter(c=>c[0]==="apply");
  assert.equal(writes.length,1);
  assert.equal(writes[0][1].confirmation,"one/artifacts_only");
  write.resolve({...receipt(writes[0][1]),cleanupPending:["temp"]});
  await settle();
  assert.equal(v.refreshed.length,1);
  assert.match(v.box.textContent,/清理/);
  assert.equal(v.button(apply),undefined);
});

test("incomplete or mismatched previews and read-only sessions never enable apply", async t => {
  const v = await open(t);
  for (const change of [{chatId:"x"},{checkpointId:"wrong"},{mode:"chat_only"},{confirmation:" "},
    {filesToRestore:null},{filesToRemove:[{}]},{applicable:undefined},{applicable:false,componentStatus:"旧记录"}]) {
    v.handlers.preview = a => ({...plan(a),...change});
    await v.select(choose,"one");
    assert.equal(v.button(apply),undefined,JSON.stringify(change));
    assert.ok(v.find("role","alert"));
    await v.select(choose,"");
  }
  v.handlers.preview = plan;
  await v.select(choose,"two");
  const stale = v.button(apply).events.click;
  v.render({writable:false});
  await settle();
  stale({preventDefault(){}});
  await v.select(choose,"one");
  assert.equal(v.button(apply),undefined);
  assert.equal(v.button("新建快照"),undefined);
  assert.equal(v.calls.filter(c=>c[0]==="apply").length,0);
});

test("a rejected write requires a fresh preview and a bad receipt cannot report success", async t => {
  let error = true;
  const v = await open(t,{apply:a=>{
    if (error) throw Error("外部修改");
    return {...receipt(a),checkpointId:"bad"};
  }});
  await v.select(choose,"one");
  await v.click(apply);
  assert.match(v.box.textContent,/外部修改/);
  assert.equal(v.button(apply),undefined);
  error = false;
  await v.click("重新预演");
  await v.click(apply);
  assert.match(v.box.textContent,/回执/);
  assert.equal(v.button(apply),undefined);
  assert.equal(v.refreshed.length,0);
});

test("retry refresh after a committed write never sends it again", async t => {
  let count = 0;
  const v = await open(t, {}, {onRewound:async()=>{ if (++count===1) throw Error("离线"); }});
  await v.select(choose,"one");
  await v.click(apply);
  assert.match(v.box.textContent,/已回退/);
  assert.match(v.box.textContent,/离线/);
  await v.click("重新刷新");
  assert.equal(count,2);
  assert.equal(v.calls.filter(c=>c[0]==="apply").length,1);
  assert.doesNotMatch(v.box.textContent,/离线/);
});

test("creation must be acknowledged and listed before selecting the new checkpoint", async t => {
  const v = await open(t,{checkpoint:()=>({checkpoint:{...other,chatId:"unknown"}})});
  await v.click("新建快照");
  assert.ok(v.find("role","alert"));
  assert.equal(v.calls.at(-1)[0],"checkpoint");
  v.handlers.checkpoint = () => ({checkpoint:other});
  await v.click("新建快照");
  assert.equal(v.calls.at(-3)[1].summaryOnly,true);
  assert.equal(v.calls.at(-1)[1].checkpointId,"two");
  assert.ok(v.button(apply));
});

test("failed listing offers retry, rejects foreign records and shows actual abandoned branch", async t => {
  const v = await open(t,{list:()=>({...list,checkpoints:[{...cp,chatId:"other"}]})});
  assert.ok(v.find("role","alert"));
  assert.equal(v.find("aria-label",choose),undefined);
  v.handlers.list = () => ({ ...list,forks:[{id:"branch",abandonedChat:"old/c",mode:"chat_only",targetCheckpointId:"one",turnCount:3,fileCount:1}] });
  await v.click("重新加载");
  assert.ok(v.find("href","/project/p/chat/old%2Fc"));
  assert.match(v.box.textContent,/3 轮/);
});

test("completed write for a previous chat does not notify or overwrite the new session", async t => {
  const deferred = Promise.withResolvers();
  const v = await open(t,{apply:()=>deferred.promise});
  await v.select(choose,"one");
  await v.click(apply);
  v.render({session:{id:"other"}});
  await settle();
  deferred.resolve(receipt({chat:"c",checkpointId:"one",mode:"full_atomic"}));
  await settle();
  assert.equal(v.refreshed.length,0);
  assert.doesNotMatch(v.box.textContent,/已回退|原稿/);
});

test("a partial, unarchived or differently scoped receipt never claims a complete rollback", async t => {
  const v = await open(t);
  await v.select(choose,"one");
  for (const change of [{restoredFiles:["unrelated.tex"]},{removedFiles:[]},{mode:"chat_only"},
    {forkId:" "},{cleanupPending:null}]) {
    v.handlers.apply = a=>({...receipt(a),...change});
    await v.click(apply);
    assert.match(v.box.textContent,/回执/);
    assert.doesNotMatch(v.box.textContent,/已回退/);
    await v.click("重新预演");
  }
  assert.equal(v.refreshed.length,0);
});

test("a failed list refresh retains the receipt and only repeats the list request", async t => {
  const v = await open(t);
  await v.select(choose,"one");
  v.handlers.list = () => {throw Error("列表读取失败");};
  await v.click(apply);
  assert.match(v.box.textContent,/已回退/);
  assert.match(v.box.textContent,/列表读取失败/);
  v.handlers.list = () => list;
  await v.click("重新加载");
  assert.equal(v.refreshed.length,1);
  assert.deepEqual(v.calls.map(c=>c[0]),["list","preview","apply","list","list"]);
});

test("a draft survives chat rollback, and file rollback waits until the draft is resolved", async t => {
  const v = await open(t);
  await v.click("文件");
  await v.click("新文件");
  const draft = v.find("aria-label","新文件内容");
  draft.value = "unsaved";
  draft.fire("input");
  await settle();
  await v.click("历史快照");
  await v.select(choose,"one");
  assert.match(v.box.textContent,/草稿/);
  assert.equal(v.button(apply),undefined);
  await v.select(range,"chat_only");
  await v.click(apply);
  await v.click("文件");
  assert.equal(v.find("aria-label","新文件内容").value,"unsaved");
  assert.equal(v.refreshed.length,1);
});

test("switching to files during apply still refreshes the same chat once", async t => {
  const pending = Promise.withResolvers();
  const v = await open(t,{apply:()=>pending.promise});
  await v.select(choose,"one");
  await v.click(apply);
  await v.click("文件");
  pending.resolve(receipt({chat:"c",checkpointId:"one",mode:"full_atomic"}));
  await settle();
  assert.equal(v.refreshed.length,1);
  assert.equal(v.find("data-rewind-drawer","true"),undefined);
});

test("empty responses and a foreign chat receipt have explicit errors", async t => {
  const v = await open(t,{preview:()=>null,apply:()=>null});
  await v.select(choose,"one");
  assert.match(v.box.textContent,/预演目标/);
  v.handlers.preview = plan;
  await v.click("重新预演");
  await v.click(apply);
  assert.match(v.box.textContent,/回执/);
  v.handlers.apply = a=>({...receipt(a),activeChat:"wrong"});
  await v.click("重新预演");
  await v.click(apply);
  assert.match(v.box.textContent,/回执/);
  assert.equal(v.refreshed.length,0);
});

test("the same turn shortcut can be opened again and contradictory scopes cannot be confirmed", async t => {
  const target = {project:"p",chat:"c",turn:"t"};
  const v = await open(t, {}, {rewindTarget:target});
  await v.select(choose,"two");
  const old = v.button(apply).events.click;
  v.render({rewindTarget:{...target}});
  await settle();
  assert.equal(v.calls.at(-1)[1].checkpointId,"one");
  old({preventDefault(){}});
  assert.equal(v.calls.at(-1)[0],"preview");
  v.handlers.preview = a=>({...plan(a),filesToRemove:["paper.tex"],turnsToHide:["turn"]});
  for (const mode of ["chat_only","artifacts_only"]) {
    await v.select(range,mode);
    assert.equal(v.button(apply),undefined);
    assert.match(v.box.textContent,/范围/);
  }
});

test("one create click pair issues one request and the old callback is inert after leaving history", async t => {
  const pending = Promise.withResolvers();
  const v = await open(t,{checkpoint:()=>pending.promise});
  const create = v.button("新建快照").events.click;
  create({preventDefault(){}});
  create({preventDefault(){}});
  await settle();
  pending.resolve({checkpoint:other});
  await settle();
  await v.click("文件");
  create({preventDefault(){}});
  await settle();
  assert.equal(v.calls.filter(c=>c[0]==="checkpoint").length,1);
});
