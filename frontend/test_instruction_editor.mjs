import assert from "node:assert/strict";
import test from "node:test";
import {InstructionEditor} from "./ui/instruction-editor.mjs";
import * as instructions from "./ui/instruction-editor.mjs";

test("quit waits for every scoped save, and a conflict keeps its draft and scope",async()=>{
  const first=fixture(),second=fixture();
  await Promise.all([first.editor.refresh(),second.editor.refresh()]);
  let resume;first.hold(new Promise(resolve=>{resume=resolve;}));
  first.editor.change("主机设置");
  second.overwrite();second.editor.change("工程草稿");
  const editors=new Map([[null,first.editor],["project-A",second.editor]]);
  const quitting=instructions.flushForExit(editors);
  resume();
  await assert.rejects(quitting,e=>e.project==="project-A" && e.message.includes("草稿"));
  assert.deepEqual(first.writes,["主机设置"]);assert.equal(second.editor.state.text,"工程草稿");
  await second.editor.reloadDisk();await instructions.flushForExit(editors);
});

test("a chat draft that blocks quit identifies the project and conversation to reopen",async()=>{
  const {editor,overwrite}=fixture();
  await editor.refresh();
  overwrite();
  editor.change("未写入的会话草稿");
  await assert.rejects(instructions.flushForExit(new Map([["project-A/chat-B",editor]])),
    error=>error.project==="project-A" && error.chat==="chat-B");
  assert.equal(editor.state.text,"未写入的会话草稿");
  await editor.reloadDisk();
  await instructions.flushForExit(new Map([["project-A/chat-B",editor]]));
});

test("quit blocks a dirty draft even when saving fails without a version conflict",async()=>{
  const editor=new InstructionEditor(async(action)=>{
    if(action==="agent-file")return {content:"disk",exists:true,version:"1"};
    throw new Error("临时写入失败");
  });
  await editor.refresh();
  editor.change("keep this draft");
  await assert.rejects(instructions.flushForExit(new Map([["project-A/chat-B",editor]])),
    error=>error.chat==="chat-B" && error.message.includes("临时写入失败"));
  assert.equal(editor.state.conflict,false);
  assert.equal(editor.state.text,"keep this draft");
});

function fixture(){
  let file={content:"磁盘一",exists:true,version:"v1"};
  const writes=[];
  let delay=null;
  async function request(action,args){
    if(action==="agent-file")return {...file};
    if(delay)await delay;
    if(args.version!==file.version)throw Object.assign(new Error("磁盘已改变"),{status:409});
    writes.push(args.content);
    return file={content:args.content,exists:true,version:"v"+(writes.length+1)};
  }
  return {editor:new InstructionEditor(request),writes,overwrite:()=>{file={content:"另一窗口",version:"other",exists:true};},
    hold:promise=>{delay=promise;}};
}
test("a window cannot enable editing while a quit holds the exclusive lock",async()=>{
  const locks=navigator.locks;
  let granted=false;
  await instructions.quitWithDrafts(new Map(),locks,async()=>{
    const leave=instructions.enableEditing(locks,()=>{granted=true;});
    await new Promise(done=>setTimeout(done,20));leave();
    assert.equal(granted,false);
  });
  const canEdit=Promise.withResolvers();
  const leave=instructions.enableEditing(locks,canEdit.resolve);
  await canEdit.promise;
  await assert.rejects(instructions.quitWithDrafts(new Map(),locks,()=>assert.fail()),/另一窗口/);
  leave();
  await instructions.quitWithDrafts(new Map(),locks,()=>{granted=true;});
  assert.equal(granted,true);
});
test("serializes edits while an earlier save is in progress",async()=>{
  const f=fixture(),e=f.editor;
  await e.refresh();e.change("初稿");
  let resume;f.hold(new Promise(r=>{resume=r;}));
  const saving=e.flush();await Promise.resolve();e.change("终稿");
  const final=e.flush();resume();await Promise.all([saving,final]);
  assert.deepEqual(f.writes,["初稿","终稿"]);assert.equal(e.state.text,"终稿");assert.equal(e.dirty(),false);
});
test("dispatch waits for the last save and rejects a conflicting draft",async()=>{
  const f=fixture(),e=f.editor;await e.refresh();
  let resume;f.hold(new Promise(r=>{resume=r;}));
  e.change("发送前的终稿");const saved=e.beforeSend();await Promise.resolve();
  assert.equal(e.dirty(),true);resume();await saved;assert.deepEqual(f.writes,["发送前的终稿"]);
  f.overwrite();e.change("保留在此窗口");
  await assert.rejects(e.beforeSend(),/人格与指令/);assert.equal(e.state.text,"保留在此窗口");
});
test("unsaved changes without a version conflict block dispatch",async()=>{
  const e=new InstructionEditor(async action=>{
    if(action==="agent-file")return {content:"",exists:false,version:"absent"};
    throw new Error("存储暂不可用");
  });
  await e.refresh();e.change("保留此稿");
  await assert.rejects(e.beforeSend(),/存储暂不可用/);
  assert.equal(e.state.conflict,false);assert.equal(e.dirty(),true);
});
test("keeps a conflicting draft until explicit reload",async()=>{
  const f=fixture(),e=f.editor;await e.refresh();f.overwrite();e.change("未覆盖草稿");
  await e.refresh();assert.equal(e.state.conflict,true);assert.equal(e.state.text,"未覆盖草稿");
  await e.flush();assert.deepEqual(f.writes,[]);
  await e.reloadDisk();assert.equal(e.state.text,"另一窗口");assert.equal(e.dirty(),false);
});
test("re-reading does not overwrite edits made during the read",async()=>{
  let returned;
  const e=new InstructionEditor(async()=>returned?await returned:{version:"orig",content:"原稿",exists:true});
  await e.refresh();let finish;returned=new Promise(r=>{finish=r;});
  const reload=e.refresh();await new Promise(r=>setTimeout(r,0));e.change("输入中");
  finish({version:"new",content:"外部",exists:true});await reload;
  assert.equal(e.state.text,"输入中");assert.equal(e.state.conflict,true);await e.flush();
});
