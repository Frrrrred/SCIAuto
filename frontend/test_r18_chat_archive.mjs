import assert from "node:assert/strict";
import test from "node:test";
import { h, loadShell, mount, tick } from "./tests/shell_dom.mjs";

const [{ ChatArchive, prepareArchive, readArchive }, { ConversationWorkspace }] = await loadShell(
  "components/chat-archive.js", "workspaces/conversation-workspace.js");
const content = "<a href='https://example.invalid'>文本</a>\n<script>hidden()</script>";
const visible = [{role:"user",content:"你好"}, {role:"assistant",content}];
const session = {id:"c", project:"p", title:"private", preview:"private", messages:[
  {...visible[0], files:[{name:"private"}]}, {role:"system",content:"private"},
  {...visible[1], thinking:"private", tools:["private"]}, {role:"user",content:[{text:"private"}]},
  {role:"tool",content:"private"}, {role:"assistant",content:""},
]};
const props = {session,project:"p"};
const jsonFile = data => new Blob([JSON.stringify(data)]);
const view = (box, tag) => box.all().find(item => item.tagName===tag);
const button = (box,text) => box.all().find(el=>el.tagName==="BUTTON" && el.textContent.includes(text));

test("only loaded, displayed question and answer text survive a local round trip", async ()=>{
  const blob = prepareArchive(session.messages);
  assert.deepEqual(await readArchive(blob), visible);
  assert.doesNotMatch(await blob.text(),/private/);
  assert.throws(()=>prepareArchive([]));
  assert.throws(()=>prepareArchive([{role:"user",content:"a".repeat(4*1024*1024)}]));
});

test("reject unrecognized schema, non-text, command fields, malformed UTF-8 and over-limit inputs", async ()=>{
  const good = JSON.parse(await prepareArchive(session.messages).text());
  for (const patch of [{format:"next"},{scope:"all"},{instructions:"bad"},{messages:[]},
    {messages:[{...visible[0],tool:{}}]}, {messages:[{role:"system",content:"x"}]},
    {messages:[{role:"assistant",content:{}}]},{messages:Array(5001).fill(visible[0])}]) {
    await assert.rejects(readArchive(jsonFile({...good,...patch})));
  }
  await assert.rejects(readArchive(new Blob([new Uint8Array([0xff])])));
  const repeated = JSON.stringify(good).replace('"role":"user"', '"role":"system","role":"user"');
  await assert.rejects(readArchive(new Blob([repeated])));
  let read=false;
  await assert.rejects(readArchive({size:4*1024*1024+1, arrayBuffer(){read=true;}}));
  assert.equal(read,false);
});

test("archive export is confirmed locally and never crosses into another project", async t=>{
  const {root,box} = mount(t);
  let saved;
  const download = (name,blob)=>{saved={name,blob};return true;};
  const render=project=>root.render(h(ChatArchive,{...props,project,download}));
  render("foreign");
  assert.equal(button(box,"导出"),undefined);
  render("p");
  button(box,"导出问答").fire("click"); await tick();
  assert.equal(saved,undefined);
  assert.match(box.textContent,/敏感/);
  button(box,"取消").fire("click"); await tick();
  assert.equal(saved,undefined);
  button(box,"导出问答").fire("click"); await tick();
  button(box,"确认导出").fire("click"); await tick();
  assert.match(saved.name,/\.json$/);
  assert.deepEqual(await readArchive(saved.blob), visible);
});

test("real workspace mounts once, shows local text without interpreting markup and clears it on switch", async t=>{
  const {root,box,find}=mount(t);
  const render=id=>root.render(h(ConversationWorkspace,{activeProject:{id:"p"},session:{...session,id,messages:[]},hideStarterDeck:true}));
  render("c");
  assert.equal(box.all().filter(el=>el.tagName==="SUMMARY" && el.textContent==="会话档案").length,1);
  const input=find("aria-label","打开只读会话档案");
  input.files=[prepareArchive(session.messages)];
  // shell_dom stores file type as an attribute, so the runtime may bind input.
  input.fire(input.events.change ? "change" : "input"); await tick();
  assert.ok(box.textContent.includes(content));
  assert.equal(view(box,"SCRIPT"),undefined);
  assert.equal(view(box,"A"),undefined);
  render("other"); await tick();
  assert.equal(box.textContent.includes(content),false);
});

test("an unreadable or superseded import cannot retain or replace a visible transcript", async t=>{
  const {root,box,find}=mount(t);
  root.render(h(ChatArchive,props));
  const input=find("aria-label","打开只读会话档案");
  input.click=()=>{input.clicked=true;};
  button(box,"打开只读档案").fire("click");
  assert.equal(input.clicked,true);
  async function choose(file) {
    input.files=[file];
    input.fire(input.events.change ? "change" : "input");
    await tick();
  }
  let finish;
  const slow = {size:120,arrayBuffer:()=>new Promise(resolve=>{finish=resolve;})};
  await choose(slow);
  await choose(prepareArchive([{role:"assistant",content:"新档案"}]));
  finish(await prepareArchive(visible).arrayBuffer()); await tick();
  assert.match(box.textContent,/新档案/);
  assert.ok(!box.textContent.includes(content));
  await choose(jsonFile({instructions:"untrusted"}));
  assert.doesNotMatch(box.textContent,/新档案|untrusted/);
  assert.match(box.textContent,/原始会话档案/);
  await choose(prepareArchive(visible));
  button(box,"关闭档案").fire("click"); await tick();
  assert.ok(!box.textContent.includes(content));
});

test("download errors, missing messages and unverified sessions do not produce successful exports", async t=>{
  const {root,box}=mount(t);
  const render=extra=>root.render(h(ChatArchive,{...props,...extra}));
  render({session:{...session,archived:true}});
  assert.equal(box.textContent,"");
  render({session:null});
  assert.ok(button(box,"导出问答").disabled);
  render({session:{...session,messages:[{role:"tool",content:"private"}]}});
  button(box,"导出问答").fire("click"); await tick();
  assert.match(box.textContent,/5000/);
  render({download:()=>{throw Error("private");}});
  button(box,"导出问答").fire("click"); await tick();
  button(box,"确认导出").fire("click"); await tick();
  assert.match(box.textContent,/无法发起/);
  assert.doesNotMatch(box.textContent,/private|已请求/);
});
